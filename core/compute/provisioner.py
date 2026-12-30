"""Workspace provisioning orchestrator.

Orchestrates DB + Kubernetes state for compute workspaces:
create / start / stop / delete. Keeps the route layer thin and makes it
easy to add retries, audit entries, and event emission in one place.

Ported from CribPOC's ``create_workspace`` / ``stop_workspace`` /
``start_workspace`` / ``delete_workspace`` in ``app/app.py`` lines 197-615.
Adapted for Catalyst:

  * One namespace per workspace (``catalyst-ws-<slug>``) instead of a
    shared ``workspaces`` namespace.
  * Runtime/package defs come from the Supabase App DB.
  * Bootstrap tokens stored encrypted; injected via per-workspace Secret.
  * No direct calls to the k8s API — routed through :class:`K8sClient`.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import os
import re
import secrets
import shlex
import time
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional
from uuid import UUID

import httpx

from core.api_keys import is_app_key
from core.compute import names
from core.compute.config import ComputeSettings, get_compute_settings
from core.compute.env_errors import EnvInjectionError, EnvVarError
from core.compute.env_repository import EnvVarRepository
from core.compute.env_service import EnvVarService, env_block_size
from core.compute.k8s_client import (
    ContainerResources,
    InitContainerSpec,
    K8sClient,
    WorkspacePodSpec,
)
from core.compute.lake_declaration import DEPLOY_KEY_CONTAINERS, declared_lake_tables
from core.compute.metrics import record_provisioning_duration
from core.compute.repository import (
    TRANSFER_MESSAGE,
    ComputeRepository,
)
from core.compute.retained import is_deleted
from core.compute.retired import refuse_if_retired
from core.compute.ssh_keys import build_authorized_keys
from models.compute import (
    PackageRequirement,
    RuntimeType,
    Workspace,
    WorkspaceStatus,
)

logger = logging.getLogger(__name__)

# Change of owner (CAT-399): how long the old pod may take to go. Nobody waits
# for it in a request, and seen live it can take longer than a minute.
TRANSFER_TEARDOWN_SECONDS = 300
TRANSFER_POLL_SECONDS = 1.0
OWNER_CHANGED = "the Runtime was changed meanwhile; read it again and retry"
BEING_TRANSFERRED = "its owner is being changed; try again in a few minutes"
# A stop or delete still marked as under way after this long was cut off.
CUT_OFF_SECONDS = 60


class TransferFailed(Exception):
    """The change of owner did not happen; the former owner still owns it.
    ``status`` is what is known of the application now."""

    def __init__(self, reason: str, status: WorkspaceStatus = WorkspaceStatus.STOPPED):
        super().__init__(reason)
        self.status = status


def _younger_than(moment: Any, seconds: int) -> bool:
    if not isinstance(moment, datetime):
        return False
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - moment < timedelta(seconds=seconds)


def _parse_cpu(value: str) -> float:
    """Parse a k8s CPU quantity ("16", "500m") to vCPU cores."""
    try:
        v = str(value).strip()
        return float(v[:-1]) / 1000.0 if v.endswith("m") else float(v)
    except (ValueError, AttributeError):
        return 0.0


def _parse_memory_mib(value: str) -> int:
    """Parse a k8s memory quantity ("32Gi", "512Mi") to MiB."""
    try:
        v = str(value).strip()
        for suffix, factor in (("Gi", 1024), ("Mi", 1), ("G", 1000), ("M", 1)):
            if v.endswith(suffix):
                return int(float(v[:-len(suffix)]) * factor)
        return int(float(v) / (1024 * 1024))  # bytes
    except (ValueError, AttributeError):
        return 0



# Runtimes whose auth accepts a URL query parameter (so we can inject the
# workspace token into the Open URL and skip the login form entirely).
# Anything not in this set runs with auth disabled and relies on slug
# obscurity + Catalyst-level access control for protection.
_RUNTIMES_SUPPORTING_URL_TOKEN = {"jupyterlab"}

# Writes ~/.ssh/authorized_keys for the uid-1000 user from a base64 payload
# in $1. Runs via pod-exec (as root — the runtime entrypoint drops privileges
# for the app only). POSIX sh: must run on busybox ash (Alpine-based images).
# The home dir lives on the PVC, so the file survives restarts and resumes.
_SSH_KEY_SYNC_SCRIPT = r"""set -e
U=$(awk -F: '$3==1000{print $1; exit}' /etc/passwd)
H=$(awk -F: '$3==1000{print $6; exit}' /etc/passwd)
[ -n "$U" ] && [ -n "$H" ] || { echo "no uid-1000 user"; exit 1; }
mkdir -p "$H/.ssh"
printf '%s' "$1" | base64 -d > "$H/.ssh/authorized_keys"
chown -R 1000:1000 "$H/.ssh"
chmod 700 "$H/.ssh"
chmod 600 "$H/.ssh/authorized_keys"
# StrictModes: fsGroup=1000 leaves the PVC root root-owned and group-writable,
# which makes sshd refuse pubkey auth. Owner-write is all uid 1000 needs.
chown 1000 "$H" 2>/dev/null || true
chmod g-w,o-w "$H" 2>/dev/null || true
# Portable OpenSSH without PAM (Alpine) refuses '!'-locked accounts entirely.
# '*' still blocks password auth but permits pubkey.
sed -i "s/^\($U:\)!!*/\1*/" /etc/shadow 2>/dev/null || true
echo ok
"""

# Where a headless batch Agent Runtime's prompt is mounted (ConfigMap volume),
# read by the agent image's entrypoint via CATALYST_AGENT_PROMPT_FILE.
_AGENT_PROMPT_DIR = "/opt/agent"
_AGENT_PROMPT_PATH = f"{_AGENT_PROMPT_DIR}/prompt.txt"


# Init-container name → provision_phase code. Names must match those set
# in :meth:`WorkspaceProvisioner._build_pod_spec`.
_INIT_CONTAINER_TO_PHASE: dict[str, str] = {
    "install-packages": "installing_packages",
    "clone-repo": "cloning_repo",
}


def build_open_url(*, base_url: str, runtime_slug: str, token: str) -> str:
    """Build the runtime-specific "open in browser" URL with token injected.

    Returns ``base_url`` unchanged when the runtime doesn't support URL-based
    auth (or when no token is available). JupyterLab is the only runtime we
    know accepts ``?token=<token>``; everything else runs auth-disabled.
    """
    if not token or runtime_slug not in _RUNTIMES_SUPPORTING_URL_TOKEN:
        return base_url
    sep = "&" if "?" in base_url else "?"
    return f"{base_url}{sep}token={token}"


# ---------------------------------------------------------------------------
# Token encryption
# ---------------------------------------------------------------------------


def _encrypt_token(plaintext: str, key: str) -> str:
    """Encrypt a workspace bootstrap token for at-rest storage.

    If no key is configured, falls back to base64 encoding with a warning
    — OK for development. Production deployments MUST set
    ``COMPUTE_TOKEN_ENCRYPTION_KEY``.
    """
    if not key:
        logger.warning(
            "COMPUTE_TOKEN_ENCRYPTION_KEY is not set; workspace tokens will be "
            "stored un-encrypted. Set a Fernet key for production use."
        )
        return "plain:" + base64.urlsafe_b64encode(plaintext.encode("utf-8")).decode("ascii")
    try:
        from cryptography.fernet import Fernet  # type: ignore
        return "fernet:" + Fernet(key.encode("utf-8")).encrypt(
            plaintext.encode("utf-8")
        ).decode("ascii")
    except Exception as e:  # pragma: no cover - optional dep
        logger.error("Fernet encryption failed: %s; falling back to plaintext", e)
        return "plain:" + base64.urlsafe_b64encode(plaintext.encode("utf-8")).decode("ascii")


def _decrypt_token(stored: str, key: str) -> str:
    """Inverse of :func:`_encrypt_token`."""
    if stored.startswith("plain:"):
        return base64.urlsafe_b64decode(stored[len("plain:"):].encode("ascii")).decode("utf-8")
    if stored.startswith("fernet:") and key:
        from cryptography.fernet import Fernet  # type: ignore
        return Fernet(key.encode("utf-8")).decrypt(
            stored[len("fernet:"):].encode("ascii")
        ).decode("utf-8")
    raise ValueError("Unrecognized token encoding")


# ---------------------------------------------------------------------------
# Resolved config for a create-workspace request
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ResolvedWorkspaceConfig:
    slug: str
    name: str
    description: Optional[str]
    runtime_id: UUID
    runtime_slug: str
    runtime_image: str
    runtime_app_port: int
    package_id: Optional[UUID]
    package_name: Optional[str]
    package_requirements: list[PackageRequirement]
    template_id: Optional[UUID]
    cpus: float
    memory_mb: int
    storage_gb: int
    runtime_type: str = "development"
    runtime_version_id: Optional[UUID] = None
    runtime_version_number: Optional[int] = None
    project_clone_url: Optional[str] = None
    project_git_token: Optional[str] = None
    # Explicit Workspace scope for a Project-less Agent pod (fc2ee8af D2).
    workspace_ref: Optional[str] = None
    # Headless parity (fc2ee8af D12): run as the Workspace service account — its sealed key is the
    # pod's lake credential (no owner key is minted) and the SA is the run principal.
    headless_service_account_id: Optional[UUID] = None
    # Application-type fields (v1.3). None/default for development Runtimes.
    subdomain: Optional[str] = None
    app_command: Optional[str] = None
    app_port: Optional[int] = None
    app_health_path: Optional[str] = None
    access_tier: str = "workspace"
    config_source: Optional[str] = None
    # Declared lake tables (CAT-384). None: the Runtime gets its owner's key.
    lake_tables: Optional[tuple[str, ...]] = None
    # Agent-type fields (v1.4).
    protocol_port: Optional[int] = None
    always_on: bool = False
    idle_timeout_minutes: int = 30
    token_quota_monthly: Optional[int] = None
    # Headless Agent Runtime fields (spec 0caa3c5e P1). ``agent_prompt`` being
    # set is what makes a ``type: agent`` Runtime a batch (run-to-completion)
    # agent — provisioned as a k8s Job, no editor/ingress/server-password. The
    # v1.4 persistent-protocol agent leaves ``agent_prompt`` None.
    agent_prompt: Optional[str] = None
    agent_timeout_seconds: int = 900
    reaction_id: Optional[str] = None
    correlation_id: Optional[str] = None
    hibernate_on_completion: bool = False
    # Model-type fields (spec fb278c86): artifact pull coordinates injected as
    # env for the MLServer entrypoint. The pull token is version-scoped.
    model_artifact_url: Optional[str] = None
    model_pull_token: Optional[str] = None
    model_version_label: Optional[str] = None

    @property
    def is_batch_agent(self) -> bool:
        return self.runtime_type == "agent" and self.agent_prompt is not None

    @property
    def is_model(self) -> bool:
        return self.runtime_type == "model"


# Subdomains reserved for platform hosts / obvious confusables (D7).
_RESERVED_SUBDOMAINS = frozenset({
    "app", "apps", "www", "api", "admin", "auth", "login", "grafana",
    "prometheus", "models", "git", "catalyst", "foundry", "workspaces",
    "compute", "internal", "system", "static", "assets", "cdn", "mail",
    "serve",  # Model Serving external host (spec fb278c86 D8)
})


def _validate_subdomain(subdomain: "str | None") -> str:
    """Validate an app subdomain (D7): DNS-safe + not reserved. Uniqueness is
    enforced by the DB. Raises ValueError (routes map to 400)."""
    sub = (subdomain or "").strip().lower()
    if not sub:
        raise ValueError("Application Runtimes require a subdomain.")
    if not re.fullmatch(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?", sub):
        raise ValueError(
            f"Invalid subdomain '{sub}': use lowercase letters, digits, and "
            "hyphens (1-63 chars, not starting/ending with a hyphen).")
    if sub in _RESERVED_SUBDOMAINS:
        raise ValueError(f"Subdomain '{sub}' is reserved. Choose another.")
    return sub


def _fetch_foundry_yaml(clone_url: "str | None", token: "str | None",
                        internal_base: "str | None" = None) -> dict:
    """The ``app`` mapping of repo-root foundry.yaml (D5), or {} on any failure —
    a repo without foundry.yaml falls back to the panel / Container default."""
    return _read_foundry_app(clone_url, token, internal_base) or {}


def _read_foundry_app(clone_url: "str | None", token: "str | None",
                      internal_base: "str | None" = None,
                      auth: "tuple[str, str] | None" = None) -> "dict | None":
    """Fetch + parse repo-root foundry.yaml. {} when the repo has none or it has
    no ``app`` mapping; None when it could not be read.

    Fetches through the IN-CLUSTER Forgejo service: the external git host
    exposes only the machine surface (/v2, /api/packages, *.git), so the raw
    web path 404s from inside the cluster and every lookup silently failed.
    """
    if not clone_url:
        return {}
    import httpx
    import yaml
    base = clone_url[:-4] if clone_url.endswith(".git") else clone_url
    if internal_base:
        # Keep only {owner}/{repo} from the clone URL and re-root it in-cluster.
        path = "/".join(base.rstrip("/").split("/")[-2:])
        base = f"{internal_base.rstrip('/')}/{path}"
    headers = {"Authorization": f"token {token}"} if token else {}
    failed = False
    for ref in ("main", "master"):
        for name in ("foundry.yaml", "foundry.yml"):
            try:
                r = httpx.get(f"{base}/raw/branch/{ref}/{name}",
                              headers=headers, auth=auth, timeout=5.0, follow_redirects=True)
                failed = failed or r.status_code not in (200, 404)
                if r.status_code == 200 and r.text.strip():
                    data = yaml.safe_load(r.text) or {}
                    app = data.get("app") if isinstance(data, dict) else None
                    if isinstance(app, dict):
                        return app
            except Exception:
                failed = True
    return None if failed else {}


# Parse a Forgejo clone URL (…/{owner}/{repo}.git) into env-var scope refs.
_CLONE_URL_RE = re.compile(r"/([^/]+)/([^/]+?)(?:\.git)?/?$")


def _project_scope(clone_url: "str | None") -> "tuple[str | None, str | None]":
    """Derive (workspace, project_ref) from a project clone URL.

    workspace = Forgejo org = the WS workspace slug; project_ref =
    '{owner}/{repo}'. Returns (None, None) when there is no project.
    """
    if not clone_url:
        return None, None
    m = _CLONE_URL_RE.search(clone_url)
    if not m:
        return None, None
    owner, repo = m.group(1), m.group(2)
    return owner, f"{owner}/{repo}"


# ---------------------------------------------------------------------------
# Provisioner
# ---------------------------------------------------------------------------


class WorkspaceProvisioner:
    """High-level orchestrator for workspace lifecycle operations."""

    def __init__(
        self,
        repository: ComputeRepository,
        k8s: K8sClient,
        settings: Optional[ComputeSettings] = None,
    ) -> None:
        self._repo = repository
        self._k8s = k8s
        self._settings = settings or get_compute_settings()
        self._lake_repo = None  # lazy UserApiKeysRepository
        self._env_svc = None  # lazy EnvVarService

    def _env_service(self) -> EnvVarService:
        """Lazy env-var service sharing the compute app-DB connection."""
        if self._env_svc is None:
            self._env_svc = EnvVarService(
                EnvVarRepository(self._repo._connection_string),  # noqa: SLF001
                self._settings,
            )
        return self._env_svc

    async def _apply_env_injection(
        self,
        *,
        namespace: str,
        slug: str,
        workspace: "str | None",
        project_ref: "str | None",
        labels: dict,
        system_env: dict[str, str],
    ) -> tuple[list[str], list[str], list[str]]:
        """Resolve admin env for this instance, enforce the total-size guard,
        and (re)write the per-instance ConfigMap (plain) + Secret (secret).

        Returns (configmap_names, secret_names, injected_keys) for the pod
        spec's ``envFrom`` and the aggregated audit event. Rotation-safe:
        empty tiers delete any stale object so a removed var doesn't linger.
        """
        cm_name = names.workspace_envvars_cm_name(slug)
        secret_name = names.workspace_envvars_secret_name(slug)
        try:
            plain, secret = self._env_service().resolve_for_injection(
                workspace, project_ref
            )
        except EnvVarError:
            # Config error (e.g. secret set but no wrapping key) — surface it.
            raise
        except Exception as e:
            # Transient/DB error — fail soft: boot with system env only rather
            # than blocking the instance (mirrors lake/model fail-soft).
            logger.warning(
                "env-var resolution failed for %s: %s; injecting system env only",
                slug, e,
            )
            return [], [], []

        size = env_block_size(plain, secret, system_env)
        if size > self._settings.env_total_max_bytes:
            raise EnvInjectionError(
                f"environment block exceeds limit of "
                f"{self._settings.env_total_max_bytes} bytes (got {size}); "
                "reduce env vars for this workspace/project"
            )

        cm_names: list[str] = []
        secret_names: list[str] = []
        if plain:
            await self._k8s.apply_configmap(
                namespace=namespace, name=cm_name, data=plain, labels=labels
            )
            cm_names.append(cm_name)
        else:
            await self._k8s.delete_configmap(namespace, cm_name)
        if secret:
            await self._k8s.apply_secret(
                namespace=namespace, name=secret_name, string_data=secret, labels=labels
            )
            secret_names.append(secret_name)
        else:
            await self._k8s.delete_secret(namespace, secret_name)

        return cm_names, secret_names, sorted([*plain, *secret])

    async def _apply_mcp_tokens(
        self, *, namespace: str, slug: str, owner_id: "UUID | None", workspace_ref: "str | None",
        labels: dict, runtime_type: str,
    ) -> list[str]:
        """Catalyst Agents D7: (re)write the per-instance Secret holding the owner's
        enabled MCP connection tokens (``CATALYST_MCP_TOKEN_<id8>``) for a
        conversational agent pod, rotated on every spin-up/resume so a token
        refreshed or a connection revoked while hibernated takes effect now.
        Returns the Secret names for ``envFrom``. Fail-soft and value-free in logs."""
        name = names.workspace_mcp_secret_name(slug)
        env: dict[str, str] = {}
        if runtime_type == "agent" and owner_id is not None and workspace_ref:
            try:
                from services.compute.agent_mcp_wake import mcp_env_for_pod
                env = await mcp_env_for_pod(owner_id, workspace_ref)
            except Exception as e:  # never block a wake on MCP
                logger.warning("mcp token injection skipped for %s: %s", slug, e)
                env = {}
        if env:
            await self._k8s.apply_secret(namespace=namespace, name=name, string_data=env, labels=labels)
            logger.info("mcp tokens injected for %s: %s", slug, ", ".join(sorted(env)))
            return [name]
        await self._k8s.delete_secret(namespace, name)
        return []

    def _emit_injected(
        self, slug: str, workspace_id: UUID, owner_id: "UUID | None", keys: list[str]
    ) -> None:
        """Aggregated audit event per spin-up/resume: instance id, provisioning
        identity, and the KEYS injected (never values). Fail-safe."""
        try:
            from core.event_publishers import publish_compute_event

            publish_compute_event(
                "compute.envvar.injected",
                slug,
                workspace_id,
                user_id=str(owner_id) if owner_id else "system",
                data={"instance_id": str(workspace_id), "keys": keys},
            )
        except Exception as e:  # pragma: no cover - publisher already fail-safe
            logger.warning("envvar.injected event failed for %s: %s", slug, e)

    def _lake_keys(self):
        """Lazy repository for instance-bound lake credentials (shares the
        app DB connection string with the compute repository)."""
        if self._lake_repo is None:
            from core.user_api_keys_repository import UserApiKeysRepository
            self._lake_repo = UserApiKeysRepository(self._repo._connection_string)  # noqa: SLF001
        return self._lake_repo

    async def _lake_tables_on_start(self, workspace: Workspace, runtime_slug: str) -> "tuple[str, ...] | None":
        """The tables an application may read from this start on (CAT-384).

        foundry.yaml is read again, so an edit takes effect on restart, and an
        application from before CAT-384 (None: owner's key) moves over once its
        foundry.yaml has a ``lake_tables`` entry. If the file cannot be read, the
        last known answer stands."""
        if workspace.type != RuntimeType.APPLICATION:
            return None
        if runtime_slug in DEPLOY_KEY_CONTAINERS:
            return ()
        stored = None if workspace.lake_tables is None else tuple(workspace.lake_tables)
        s = self._settings
        auth = (s.forgejo_admin_user, s.forgejo_admin_password) if s.forgejo_admin_password else None
        if not workspace.project_ref or not (s.forgejo_admin_token or auth):
            return stored
        app = await asyncio.to_thread(
            _read_foundry_app, f"{s.forgejo_url.rstrip('/')}/{workspace.project_ref}.git",
            s.forgejo_admin_token or None, s.forgejo_url, None if s.forgejo_admin_token else auth)
        if app is None:
            logger.warning("foundry.yaml of %s could not be read; keeping its lake tables", workspace.slug)
            return stored
        declared = declared_lake_tables(app)
        if declared is None:
            return None if stored is None else ()
        return declared

    def _mint_lake_credential(self, owner_id: UUID, slug: str,
                              tables: "tuple[str, ...] | None" = None,
                              deploy_project: "str | None" = None) -> tuple[str, "UUID | None"]:
        """Mint a user-bound Neutron/lake credential for an instance: limited to
        ``tables`` for an application (none declared: no key), to deploying in
        ``deploy_project`` for AutoML Studio, else (None) with the owner's rights.

        Returns (full_key, key_id). Fail-soft: if the key store is
        unavailable, provisioning proceeds without lake creds rather than
        failing the whole instance."""
        if tables is not None and not tables and not deploy_project:
            return "", None
        try:
            # Unique suffix so a rotated key doesn't collide with the
            # still-present (deactivated) old row on the (user, name) unique
            # constraint.
            suffix = secrets.token_hex(4)
            from core.user_api_keys_repository import LAKE_KEY_TTL_HOURS
            return self._lake_keys().create_instance_key(
                owner_id, name=f"workspace-lake-{slug}-{suffix}",
                expires_in_hours=LAKE_KEY_TTL_HOURS,
                **({"deploy_project": deploy_project} if deploy_project
                   else {"tables": tables} if tables else {}))
        except Exception as e:
            logger.warning("lake credential mint failed for %s: %s", slug, e)
            return "", None

    def _headless_lake_key(self, service_account_id: UUID, slug: str, workspace_ref: Optional[str]) -> str:
        """The Workspace service account's sealed API key (fc2ee8af D12) — opened only here, for the
        pod env, and only when the sealed row belongs to the pod's own Workspace. Fail-soft like the
        user-key mint: a missing/unreadable/foreign key boots the pod without a lake credential
        (every lake call then fails loudly as unauthenticated)."""
        try:
            from core.compute import env_crypto
            from services.compute.agents import get_agents_repository
            row = get_agents_repository().get_agent_service_account_by_id(service_account_id)
            if row is None:
                logger.warning("headless pod %s: service account %s has no sealed key", slug, service_account_id)
                return ""
            if not workspace_ref or row.workspace_ref != workspace_ref:
                logger.warning("headless pod %s: service account %s belongs to workspace %r, not %r — refused",
                               slug, service_account_id, row.workspace_ref, workspace_ref)
                return ""
            return env_crypto.decrypt(row.api_key_enc, env_crypto.normalize_key(self._settings.env_wrapping_key))
        except Exception as e:
            logger.warning("headless pod %s: service account key unavailable: %s", slug, e)
            return ""

    def _purge_favorites(self, workspace_id: UUID) -> None:
        """Remove every user's star for a Workload being deleted (spec
        e9523fa8 D15). Fail-safe: a favorites problem must never block a
        teardown."""
        try:
            from services.compute.favorites import purge_favorites
            purge_favorites("workload", str(workspace_id))
        except Exception as e:
            logger.warning("favorites purge for workspace %s failed: %s", workspace_id, e)

    # The three revokes answer True when the credential is known to be dead (or
    # there was none). Stop, start and delete go on either way; a change of
    # owner does not (CAT-399).

    def _revoke_lake_credential(self, key_id: "UUID | None") -> bool:
        if not key_id:
            return True
        try:
            self._lake_keys().deactivate_key_by_id(key_id)
            return True
        except Exception as e:
            logger.warning("lake credential revoke failed (%s): %s", key_id, e)
            return False

    def _lake_env(self, lake_key: str, runtime_slug: str = "") -> dict[str, str]:
        """Env vars a container uses to query the lake AS the provisioning
        user, so Shield applies that user's masking/row policies."""
        if not lake_key:
            return {}
        if runtime_slug in DEPLOY_KEY_CONTAINERS:
            return {"CATALYST_DEPLOY_KEY": lake_key}
        api_base = self._settings.api_internal_url
        if is_app_key(lake_key):  # SQL only: the Iceberg catalog refuses it
            return {"CATALYST_API_URL": api_base, "CATALYST_API_KEY": lake_key}
        return {
            "CATALYST_API_URL": api_base,
            "CATALYST_API_KEY": lake_key,
            "CATALYST_ICEBERG_URI": f"{api_base}/v1/catalyst",
        }

    # -- Model Gateway per-instance keys (WS 29c90b93) ---------------------
    # Same lifecycle shape as the lake credential (decision 8): mint at
    # spin-up, rotate on resume, revoke on hibernate/delete. Fail-soft on
    # mint (a models outage must not block provisioning); LOUD on revoke
    # failure (a lingering valid key is a security concern — ac-3).

    def _models_enabled(self) -> bool:
        return bool(self._settings.models_adapter_url
                    and self._settings.models_internal_token)

    async def _mint_model_key(
        self, *, owner_id: UUID, owner_name: str, slug: str, workspace_id: UUID,
        key_type: str = "instance",
    ) -> tuple[str, "str | None"]:
        """Mint a Model Gateway key via the adapter keys API.

        ``key_type`` selects the TPM/RPM tier: ``instance`` (interactive, generous)
        for development Runtimes; ``agent`` (tighter — Model Gateway Decision 9) for
        headless Agent Runtimes, to contain a runaway unattended loop.
        Returns (raw_key, key_id) or ("", None) on failure."""
        if not self._models_enabled():
            return "", None
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                resp = await client.post(
                    f"{self._settings.models_adapter_url.rstrip('/')}/keys",
                    headers={"X-Internal-Token": self._settings.models_internal_token},
                    json={
                        "key_type": key_type,
                        "workspace": slug,
                        "instance_id": str(workspace_id),
                        "owner_id": str(owner_id),
                        "owner_name": owner_name or "",
                    },
                )
            resp.raise_for_status()
            data = resp.json()
            return data["key"], data["key_id"]
        except Exception as e:
            logger.warning("model key mint failed for %s: %s", slug, e)
            return "", None

    async def _revoke_model_key(self, key_id: "str | None") -> bool:
        if not key_id:
            return True
        if not self._models_enabled():
            return False
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                resp = await client.delete(
                    f"{self._settings.models_adapter_url.rstrip('/')}/keys/{key_id}",
                    headers={"X-Internal-Token": self._settings.models_internal_token},
                )
            if resp.status_code not in (204, 404):
                # Not swallowed: surface loudly (ac-3). Teardown continues so
                # a models hiccup can't strand a namespace.
                logger.error("model key revoke for key_id=%s returned %s: %s",
                             key_id, resp.status_code, resp.text[:200])
                return False
            return True
        except Exception as e:
            logger.error("model key revoke FAILED for key_id=%s: %s", key_id, e)
            return False

    # -- Model Serving instance tokens (spec fb278c86 phase 3, D13) --------
    # Same lifecycle as the gateway key: mint at spin-up, rotate on resume,
    # revoke on delete. Fail-soft mint, LOUD revoke. Tokens are workspace-
    # scoped (the instance's Forgejo org), so an instance with no project
    # association gets none.

    def _serving_enabled(self) -> bool:
        return bool(self._settings.serving_url
                    and self._settings.serving_internal_token)

    async def _mint_serving_token(
        self, *, owner_id: UUID, slug: str, workspace_id: UUID,
        workspace_org: "str | None",
    ) -> tuple[str, "str | None"]:
        if not (self._serving_enabled() and workspace_org):
            return "", None
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                resp = await client.post(
                    f"{self._settings.serving_url.rstrip('/')}/internal/serving/instance-tokens",
                    headers={"X-Internal-Token": self._settings.serving_internal_token},
                    json={
                        "workspace": workspace_org,
                        "instance_slug": slug,
                        "instance_id": str(workspace_id),
                        "owner_id": str(owner_id),
                    },
                )
            resp.raise_for_status()
            data = resp.json()
            return data["token"], data["id"]
        except Exception as e:
            logger.warning("serving token mint failed for %s: %s", slug, e)
            return "", None

    async def _revoke_serving_token(self, token_id: "str | None") -> bool:
        if not token_id:
            return True
        if not self._serving_enabled():
            return False
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                resp = await client.delete(
                    f"{self._settings.serving_url.rstrip('/')}/internal/serving/instance-tokens/{token_id}",
                    headers={"X-Internal-Token": self._settings.serving_internal_token},
                )
            if resp.status_code not in (200, 204, 404):
                logger.error("serving token revoke for %s returned %s: %s",
                             token_id, resp.status_code, resp.text[:200])
                return False
            return True
        except Exception as e:
            logger.error("serving token revoke FAILED for %s: %s", token_id, e)
            return False

    def _serving_env(self, serving_token: str) -> dict[str, str]:
        """In-cluster model inference without a deployment key: sample code's
        In-cluster toggle reads exactly these two (reserved) vars."""
        if not serving_token:
            return {}
        return {
            "CATALYST_SERVING_URL": self._settings.serving_gateway_url,
            "CATALYST_SERVING_TOKEN": serving_token,
        }

    def _model_env(self, model_key: str) -> dict[str, str]:
        """The five env vars that give a container zero-setup model access.
        The OpenAI and Anthropic SDKs read these directly."""
        if not model_key:
            return {}
        gw = self._settings.models_gateway_url.rstrip("/")
        return {
            "CATALYST_MODELS_URL": gw,
            "OPENAI_BASE_URL": f"{gw}/v1",
            "OPENAI_API_KEY": model_key,
            "ANTHROPIC_BASE_URL": gw,
            "ANTHROPIC_AUTH_TOKEN": model_key,
        }

    def _agent_env(self) -> dict[str, str]:
        """API-awareness endpoints for agent runtimes.

        The MCP server (platform, mounted at /mcp on the API) and the Foundry
        compute service, so a lake-aware agent can attach the governed MCP
        tools and read its own self-context. Credentials are NOT here — the
        agent authenticates MCP/Foundry with the per-instance user-bound
        CATALYST_API_KEY set by :meth:`_lake_env` (Shield governs per-user).
        Injected for every runtime: harmless to those that ignore it, and the
        keys are CATALYST_*-reserved so an admin var can't shadow them."""
        api_base = self._settings.api_internal_url.rstrip("/")
        mcp_url = self._settings.mcp_url or f"{api_base}/mcp"
        return {
            "CATALYST_MCP_URL": mcp_url,
            "CATALYST_FOUNDRY_API_URL": self._settings.foundry_api_url.rstrip("/"),
        }

    def _agent_spawn_env(self, cfg: "ResolvedWorkspaceConfig") -> dict[str, str]:
        """Reserved spawn env for a HEADLESS batch Agent Runtime (spec 0caa3c5e).

        The prompt is mounted as a FILE (a ConfigMap volume created alongside the
        Job) rather than passed inline, so arbitrarily large prompts and awkward
        shell metacharacters are never a problem. Reaction/correlation ids are
        passthrough (empty when the spawn is manual) — carried so the agent's
        result (Phase 2) can propagate the originating correlation id. All keys
        are CATALYST_*-reserved: an admin var can never shadow them."""
        return {
            "CATALYST_AGENT_PROMPT_FILE": _AGENT_PROMPT_PATH,
            "CATALYST_AGENT_TIMEOUT": f"{int(cfg.agent_timeout_seconds)}s",
            "CATALYST_REACTION_ID": cfg.reaction_id or "",
            "CATALYST_CORRELATION_ID": cfg.correlation_id or "",
        }

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _mint_bootstrap_token(self) -> str:
        """Generate an opaque token injected into the notebook runtime."""
        return secrets.token_urlsafe(24)

    def _generate_slug(self) -> str:
        """Generate a slug that doesn't collide with an existing workspace.

        Retries a few times in the astronomically rare event of collision on
        the 10-hex-char space.
        """
        for _ in range(5):
            candidate = names.generate_workspace_slug()
            if self._repo.get_workspace_by_slug(candidate) is None:
                return candidate
        raise RuntimeError("Could not generate unique workspace slug after retries")

    def resolve_config(
        self,
        *,
        name: str,
        description: Optional[str],
        template_id: Optional[UUID],
        runtime_id: Optional[UUID],
        package_id: Optional[UUID],
        cpus: Optional[float],
        memory_mb: Optional[int],
        storage_gb: Optional[int],
        requested_slug: Optional[str],
        runtime_type: str = "development",
        runtime_version_id: Optional[UUID] = None,
        project_clone_url: Optional[str] = None,
        project_git_token: Optional[str] = None,
        subdomain: Optional[str] = None,
        app_command: Optional[str] = None,
        app_port: Optional[int] = None,
        app_health_path: Optional[str] = None,
        access_tier: Optional[str] = None,
        always_on: Optional[bool] = None,
        idle_timeout_minutes: Optional[int] = None,
        token_quota_monthly: Optional[int] = None,
        agent_prompt: Optional[str] = None,
        agent_timeout_seconds: Optional[int] = None,
        reaction_id: Optional[str] = None,
        correlation_id: Optional[str] = None,
        hibernate_on_completion: Optional[bool] = None,
        model_artifact_url: Optional[str] = None,
        model_pull_token: Optional[str] = None,
        model_version_label: Optional[str] = None,
        workspace_ref: Optional[str] = None,
        headless_service_account_id: Optional[UUID] = None,
    ) -> ResolvedWorkspaceConfig:
        """Resolve a create-workspace request into concrete k8s inputs.

        Handles template expansion, defaults, and basic referential checks.
        Raises ``ValueError`` on bad input (routes map these to 400s).
        """
        if template_id:
            template = self._repo.get_template(template_id)
            if template is None:
                raise ValueError(f"Template {template_id} not found")
            runtime_id = runtime_id or template.runtime_id
            package_id = package_id or template.package_id
            cpus = cpus if cpus is not None else float(template.cpus)
            memory_mb = memory_mb if memory_mb is not None else int(template.memory_mb)
            storage_gb = storage_gb if storage_gb is not None else int(template.storage_gb)

        if runtime_id is None:
            raise ValueError("runtime_id is required when template_id is not set")

        runtime = self._repo.get_runtime(runtime_id)
        if runtime is None:
            raise ValueError(f"Runtime {runtime_id} not found")
        # Retired Containers (CAT-403) are refused by slug, whatever the row's
        # status says, with a message that explains why.
        refuse_if_retired(runtime.slug)
        if runtime.status.value != "ready":
            raise ValueError(f"Runtime {runtime.name} is not ready (status={runtime.status.value})")

        # Foundry Runtime type validation (D1/D2): the type must be declared by
        # the Container. All three types are live as of v1.4.
        req_type = str(getattr(runtime_type, "value", runtime_type) or "development")
        supported = [str(getattr(t, "value", t)) for t in runtime.supported_types]
        if req_type not in supported:
            raise ValueError(
                f"Container '{runtime.name}' does not support the '{req_type}' "
                f"Runtime type (supported: {', '.join(supported) or 'none'})."
            )
        # All three Runtime types are live as of v1.4.

        # ── Application process model (D5) + subdomain (D7) ─────────────────
        # Precedence for command/port/health: repo-root foundry.yaml is
        # AUTHORITATIVE, then the panel, then the Container default. For
        # third-party apps all three are absent and the image
        # entrypoint runs on the Container's app_port.
        eff_subdomain: Optional[str] = None
        eff_app_command = app_command
        eff_app_port = app_port
        eff_app_health = app_health_path
        eff_config_source: Optional[str] = None
        eff_serving_port = int(runtime.app_port)
        eff_lake_tables: Optional[tuple[str, ...]] = None
        if req_type == "application":
            eff_subdomain = _validate_subdomain(subdomain)
            foundry = _fetch_foundry_yaml(
                project_clone_url, project_git_token,
                internal_base=self._settings.forgejo_url)
            eff_lake_tables = () if runtime.slug in DEPLOY_KEY_CONTAINERS else declared_lake_tables(foundry) or ()
            f_cmd = foundry.get("command")
            f_port = foundry.get("port")
            f_health = foundry.get("health_path") or foundry.get("health")
            eff_app_command = f_cmd or app_command
            eff_app_port = f_port or app_port
            eff_app_health = f_health or app_health_path
            if f_cmd or f_port:
                eff_config_source = "foundry_yaml"
            elif app_command or app_port:
                eff_config_source = "panel"
            else:
                eff_config_source = "container"
            eff_serving_port = int(eff_app_port or runtime.app_port)
        elif req_type == "agent":
            # Agents (D12) are HEADLESS: no subdomain/UI Ingress. A v1.4
            # persistent-protocol agent serves on the Container's app_port and
            # is reached by the invocation choke point via the internal Service.
            # A HEADLESS BATCH agent (spec 0caa3c5e — spawned with a prompt)
            # instead runs to completion as a k8s Job: no server, no Service,
            # no port to gate on.
            eff_config_source = "container"
            eff_app_port = int(app_port or runtime.app_port)
            eff_serving_port = eff_app_port
        elif req_type == "model":
            # Model Deployments (spec fb278c86) are HEADLESS MLServer pods:
            # no Ingress (the serving router reaches the ClusterIP Service),
            # V2 health endpoint gates readiness, artifact pull coordinates
            # are mandatory (the entrypoint has nothing to serve without them).
            if not (model_artifact_url and model_pull_token):
                raise ValueError(
                    "Model Runtimes require model_artifact_url and "
                    "model_pull_token (provisioned via the serving service).")
            eff_config_source = "container"
            eff_app_port = int(app_port or runtime.app_port)
            eff_serving_port = eff_app_port
            eff_app_health = "/v2/health/ready"

        # Headless batch-agent knobs (spec 0caa3c5e P1). Clamp the wall-clock
        # budget to the configured ceiling; default from settings.
        is_batch_agent = req_type == "agent" and agent_prompt is not None
        eff_agent_timeout = self._settings.agent_default_timeout_seconds
        if agent_timeout_seconds:
            eff_agent_timeout = max(
                30, min(int(agent_timeout_seconds), self._settings.agent_max_timeout_seconds))

        # Resolve effective image + version. If the caller pinned a specific
        # version_id, override runtime.image with that version's tag. Otherwise
        # use the runtime's current image (which is already kept in sync with
        # active_version_id by the builder).
        resolved_image = runtime.image
        resolved_version_id: Optional[UUID] = None
        resolved_version_number: Optional[int] = None
        if runtime_version_id is not None:
            build = self._repo.get_build(runtime_version_id)
            if build is None or build.runtime_id != runtime.id:
                raise ValueError(
                    f"Runtime version {runtime_version_id} not found for runtime {runtime.name}"
                )
            if build.status.value != "complete":
                raise ValueError(
                    f"Runtime version v{build.version_number} is not complete "
                    f"(status={build.status.value})"
                )
            if build.deprecated_at is not None:
                raise ValueError(
                    f"Runtime version v{build.version_number} is deprecated "
                    "and cannot be used for new instances. Pick another version."
                )
            if build.image_tag:
                # Rewrite the runtime.image tag with the pinned version's tag.
                base = runtime.image.rsplit(":", 1)[0]
                resolved_image = f"{base}:{build.image_tag}"
            resolved_version_id = build.id
            resolved_version_number = build.version_number
        elif runtime.active_version_id is not None:
            resolved_version_id = runtime.active_version_id
            resolved_version_number = runtime.active_version_number

        package_requirements: list[PackageRequirement] = []
        package_name: Optional[str] = None
        if package_id:
            pkg = self._repo.get_package(package_id)
            if pkg is None:
                raise ValueError(f"Package bundle {package_id} not found")
            package_requirements = pkg.requirements
            package_name = pkg.name

        slug = requested_slug or self._generate_slug()
        if self._repo.get_workspace_by_slug(slug) is not None:
            raise ValueError(f"Workspace slug '{slug}' already taken")

        # Reject over-quota resource requests up front with a clear message,
        # rather than letting the pod fail to schedule against the namespace
        # ResourceQuota later (WS 3e9880f3).
        req_cpu = cpus if cpus is not None else self._settings.default_cpus
        req_mem = memory_mb if memory_mb is not None else self._settings.default_memory_mb
        quota_cpu = _parse_cpu(self._settings.ns_quota_cpu)
        quota_mem_mb = _parse_memory_mib(self._settings.ns_quota_memory)
        if quota_cpu and req_cpu > quota_cpu:
            raise ValueError(
                f"Requested {req_cpu} vCPU exceeds the workspace quota of "
                f"{quota_cpu} vCPU. Choose a smaller CPU size.")
        if quota_mem_mb and req_mem > quota_mem_mb:
            raise ValueError(
                f"Requested {req_mem} MiB RAM exceeds the workspace quota of "
                f"{quota_mem_mb} MiB. Choose a smaller RAM size.")

        return ResolvedWorkspaceConfig(

            workspace_ref=(workspace_ref or '').strip().lower() or None,
            headless_service_account_id=headless_service_account_id if (runtime_type == "agent" and workspace_ref) else None,
            slug=slug,
            name=name,
            description=description,
            runtime_id=runtime.id,
            runtime_slug=runtime.slug,
            runtime_image=resolved_image,
            # For apps the serving port is the RESOLVED app port (foundry/panel/
            # Container); development Runtimes keep the Container port.
            runtime_app_port=eff_serving_port,
            runtime_version_id=resolved_version_id,
            runtime_version_number=resolved_version_number,
            package_id=package_id,
            package_name=package_name,
            package_requirements=package_requirements,
            template_id=template_id,
            runtime_type=req_type,
            cpus=cpus if cpus is not None else self._settings.default_cpus,
            memory_mb=memory_mb if memory_mb is not None else self._settings.default_memory_mb,
            storage_gb=storage_gb if storage_gb is not None else self._settings.default_storage_gb,
            project_clone_url=project_clone_url,
            project_git_token=project_git_token,
            subdomain=eff_subdomain,
            app_command=eff_app_command,
            app_port=eff_app_port,
            app_health_path=eff_app_health,
            access_tier=str(getattr(access_tier, "value", access_tier) or "workspace"),
            config_source=eff_config_source,
            lake_tables=eff_lake_tables,
            protocol_port=(eff_serving_port if (req_type == "agent" and not is_batch_agent) else None),
            # Model Deployments are always-on by default (D14); everything
            # else defaults off.
            always_on=bool(always_on) if always_on is not None else (req_type == "model"),
            idle_timeout_minutes=int(idle_timeout_minutes) if idle_timeout_minutes else 30,
            token_quota_monthly=token_quota_monthly,
            agent_prompt=agent_prompt if is_batch_agent else None,
            agent_timeout_seconds=eff_agent_timeout,
            reaction_id=reaction_id,
            correlation_id=correlation_id,
            hibernate_on_completion=bool(hibernate_on_completion) if hibernate_on_completion is not None else False,
            model_artifact_url=model_artifact_url if req_type == "model" else None,
            model_pull_token=model_pull_token if req_type == "model" else None,
            model_version_label=model_version_label if req_type == "model" else None,
        )

    def _build_pod_spec(
        self,
        cfg: ResolvedWorkspaceConfig,
        *,
        slug: str,
        token: str,
        lake_key: str = "",
        model_key: str = "",
        serving_token: str = "",
        env_from_configmaps: "list[str] | None" = None,
        env_from_secrets: "list[str] | None" = None,
    ) -> WorkspacePodSpec:
        init_containers: list[InitContainerSpec] = []
        extra_volumes: list[tuple[str, dict]] = []
        env_vars: dict[str, str] = {"WORKSPACE_SLUG": slug}
        # Runtime self-context. CATALYST_RUNTIME lets one image that backs
        # several Containers pick its entrypoint mode; CATALYST_EDITOR_PORT is the port the app must
        # bind (the readiness probe gates on it) — the web serve command reads
        # it directly. Generic + harmless to runtimes that ignore them.
        env_vars["CATALYST_RUNTIME"] = cfg.runtime_slug
        env_vars["CATALYST_EDITOR_PORT"] = str(cfg.runtime_app_port)
        env_vars.update(self._lake_env(lake_key, cfg.runtime_slug))
        env_vars.update(self._model_env(model_key))
        env_vars.update(self._serving_env(serving_token))
        env_vars.update(self._agent_env())
        # Headless batch Agent Runtime spawn contract (spec 0caa3c5e P1): the
        # prompt (mounted as a file), the wall-clock budget, and the Reaction
        # passthrough ids. Only for batch agents — never for interactive
        # development/tui/web runtimes.
        if cfg.is_batch_agent:
            env_vars.update(self._agent_spawn_env(cfg))
        # Model Deployment pull contract (spec fb278c86): the MLServer
        # entrypoint fetches the pinned artifact from the serving service at
        # startup with a version-scoped token — no S3 credentials in the pod.
        if cfg.is_model:
            env_vars["SERVING_ARTIFACT_URL"] = cfg.model_artifact_url or ""
            env_vars["SERVING_PULL_TOKEN"] = cfg.model_pull_token or ""
            env_vars["SERVING_MODEL_VERSION"] = cfg.model_version_label or ""
        # Only inject the token for runtimes that support URL-based auth.
        # code-server has no `?token=` equivalent — its entrypoint falls
        # through to `--auth=none` when the env is absent. For
        # jupyter/marimo the token is later injected into the ``Open``
        # URL so the user never sees a login form.
        if cfg.runtime_slug in _RUNTIMES_SUPPORTING_URL_TOKEN:
            env_vars["WORKSPACE_ACCESS_TOKEN"] = token

        # Package install init container.
        if cfg.package_requirements:
            init_containers.append(
                InitContainerSpec(
                    name="install-packages",
                    image="python:3.12-slim",
                    command=[
                        "sh", "-c",
                        # Install with uv for speed; targets a shared dir that the
                        # workspace container reads via PYTHONPATH.
                        "pip install uv && "
                        "uv pip install --system "
                        "--target /home/workspace/.packages "
                        "-r /tmp/pkg/requirements.txt",
                    ],
                    volume_mounts=[
                        ("pkg-reqs", "/tmp/pkg"),
                        ("workspace-data", "/home/workspace"),
                    ],
                )
            )
            extra_volumes.append(
                (
                    "pkg-reqs",
                    {"config_map": {"name": names.workspace_packages_cm_name(slug)}},
                )
            )
            env_vars["PYTHONPATH"] = "/home/workspace/.packages"

        # Clone the Project repo into the container root at spin-up
        # (Codespaces model — working copy on the PV). Auth via a
        # short-lived token embedded in the clone URL; the init container
        # runs before the runtime so notebooks open on the cloned repo.
        if cfg.project_clone_url and not cfg.is_model:
            # Model pods carry the project association for attribution only —
            # they serve a pulled artifact and never need the working copy.
            url = cfg.project_clone_url
            if cfg.project_git_token and url.startswith("https://"):
                url = url.replace(
                    "https://", f"https://oauth2:{cfg.project_git_token}@", 1)
            # Clone to a temp dir then copy in (including .git) so a
            # non-empty PV (Longhorn's lost+found) doesn't block the clone.
            # Guarded on .git absence so resume never re-clones over work.
            clone_cmd = (
                "if [ ! -d /home/workspace/.git ]; then "
                f"rm -rf /tmp/repo && git clone {shlex.quote(url)} /tmp/repo && "
                "cp -a /tmp/repo/. /home/workspace/ && rm -rf /tmp/repo; "
                "fi; chown -R 1000:1000 /home/workspace || true"
            )
            init_containers.append(
                InitContainerSpec(
                    name="clone-repo",
                    image="alpine/git:latest",
                    command=["sh", "-c", clone_cmd],
                    volume_mounts=[("workspace-data", "/home/workspace")],
                )
            )

        return WorkspacePodSpec(
            slug=slug,
            runtime_image=cfg.runtime_image,
            runtime_app_port=cfg.runtime_app_port,
            resources=ContainerResources(cpus=cfg.cpus, memory_mb=cfg.memory_mb),
            env_vars=env_vars,
            init_containers=init_containers,
            extra_volumes=extra_volumes,
            env_from_configmaps=env_from_configmaps or [],
            env_from_secrets=env_from_secrets or [],
        )

    def _app_middleware(self, access_tier: str) -> Optional[str]:
        """Traefik middleware ref for an app's access tier (D9). Public apps use
        no auth middleware (double-gated at provision); every other tier goes
        through the shared app forward-auth (which enforces the tier per-app)."""
        tier = str(getattr(access_tier, "value", access_tier) or "workspace")
        if tier == "public":
            return None
        return f"{self._settings.system_namespace}-app-forward-auth@kubernetescrd"

    # ------------------------------------------------------------------
    # Lifecycle: create / start / stop / delete
    # ------------------------------------------------------------------

    async def create_workspace(
        self,
        *,
        cfg: ResolvedWorkspaceConfig,
        owner_id: UUID,
    ) -> Workspace:
        """Full provisioning flow: DB row → k8s namespace + workload."""
        slug = cfg.slug
        namespace = names.workspace_namespace(
            slug, self._settings.workspace_namespace_prefix
        )
        # Application Runtimes serve at <sub>.app.foundry.<domain> with the
        # wildcard app cert + the access-tier middleware (D7/D9); development
        # Runtimes keep the compute host.
        # Agents (D12) are HEADLESS — no Ingress at all, reachable only by the
        # invocation choke point via the internal ClusterIP Service.
        is_agent = cfg.runtime_type == "agent"
        is_model = cfg.is_model
        is_app = cfg.runtime_type == "application" and bool(cfg.subdomain)
        if is_model:
            # Model Deployments (spec fb278c86) are headless like agents: no
            # Ingress; only the serving router reaches the ClusterIP Service.
            ingress_host = None
            app_tls_secret = None
            app_middleware = None
        elif is_app:
            ingress_host = f"{cfg.subdomain}.{self._settings.apps_base_domain}"
            app_tls_secret: Optional[str] = self._settings.apps_tls_secret_name
            app_middleware: Optional[str] = self._app_middleware(cfg.access_tier)
        elif is_agent:
            ingress_host = None
            app_tls_secret = None
            app_middleware = None
        else:
            ingress_host = names.workspace_ingress_host(slug, self._settings.ingress_domain)
            app_tls_secret = None
            app_middleware = None

        token = self._mint_bootstrap_token()
        token_enc = _encrypt_token(token, self._settings.token_encryption_key)

        # 1) Insert DB row in 'pending' so callers see the workspace immediately.
        workspace = self._repo.create_workspace(
            slug=slug,
            name=cfg.name,
            description=cfg.description,
            runtime_id=cfg.runtime_id,
            runtime_version_id=cfg.runtime_version_id,
            runtime_type=cfg.runtime_type,
            subdomain=cfg.subdomain,
            app_command=cfg.app_command,
            app_port=cfg.app_port,
            app_health_path=cfg.app_health_path,
            access_tier=cfg.access_tier,
            config_source=cfg.config_source,
            lake_tables=cfg.lake_tables,
            protocol_port=cfg.protocol_port,
            always_on=cfg.always_on,
            idle_timeout_minutes=cfg.idle_timeout_minutes,
            token_quota_monthly=cfg.token_quota_monthly,
            package_id=cfg.package_id,
            template_id=cfg.template_id,
            cpus=cfg.cpus,
            memory_mb=cfg.memory_mb,
            storage_gb=cfg.storage_gb,
            namespace=namespace,
            ingress_host=ingress_host,
            access_token_enc=token_enc,
            owner_id=owner_id,
        )

        self._repo.log_audit(
            action="workspace.create",
            actor_id=owner_id,
            workspace_id=workspace.id,
            details={
                "slug": slug,
                "runtime_id": str(cfg.runtime_id),
                "cpus": cfg.cpus,
                "memory_mb": cfg.memory_mb,
                "storage_gb": cfg.storage_gb,
            },
        )

        # 2) Transition to provisioning and do the k8s work. Any failure
        #    flips status to 'error' with a message so callers see it.
        self._repo.update_workspace_status(
            workspace.id, WorkspaceStatus.PROVISIONING,
            status_message="Creating namespace and workload",
        )
        try:
            _org, _proj = _project_scope(cfg.project_clone_url)
            labels = names.runtime_labels(
                slug,
                runtime_id=str(workspace.id),
                runtime_type=cfg.runtime_type,
                workspace=_org,
                project=(_proj.split("/", 1)[1] if _proj and "/" in _proj else _proj),
            )

            await self._k8s.ensure_namespace(namespace, labels=labels)

            # Namespace-boundary guardrails (decisions 4-5): ResourceQuota =
            # Workspace quota, LimitRange defaults, NetworkPolicy isolation.
            # Best-effort per policy — a quota apply failure must not block
            # provisioning of an in-quota instance.
            try:
                await self._k8s.apply_resource_quota(
                    namespace,
                    cpu=self._settings.ns_quota_cpu,
                    memory=self._settings.ns_quota_memory,
                    pods=self._settings.ns_quota_pods,
                    storage=self._settings.ns_quota_storage,
                    labels=labels,
                )
                await self._k8s.apply_limit_range(
                    namespace,
                    default_cpu=str(self._settings.default_cpus),
                    default_memory=f"{self._settings.default_memory_mb}Mi",
                    labels=labels,
                )
                if is_model:
                    # MLServer pods are SEALED: ingress only from the serving
                    # router (+ kubelet probes). Without this, in-cluster
                    # callers could bypass the router's auth (fb278c86 D10).
                    await self._k8s.apply_model_network_policy(namespace, labels=labels)
                else:
                    await self._k8s.apply_network_policy(
                        namespace, labels=labels,
                        allow_ssh=(cfg.runtime_type == "development"))
            except Exception as e:
                logger.warning("namespace guardrails for %s: %s", slug, e)

            # Copy the wildcard TLS secret so the per-workspace Ingress can
            # reference it. Best-effort — if the source secret is missing
            # we surface the error, since HTTPS ingress won't work without it.
            try:
                await self._k8s.copy_secret(
                    source_namespace=self._settings.system_namespace,
                    source_name=self._settings.tls_secret_name,
                    target_namespace=namespace,
                )
            except Exception as e:
                logger.warning(
                    "copy_secret failed for %s (workspace HTTPS may not work): %s",
                    slug, e,
                )

            # Apps also need the wildcard app cert copied in for their
            # <sub>.app.foundry.<domain> Ingress (D8).
            if is_app:
                try:
                    await self._k8s.copy_secret(
                        source_namespace=self._settings.system_namespace,
                        source_name=self._settings.apps_tls_secret_name,
                        target_namespace=namespace,
                    )
                except Exception as e:
                    logger.warning("app cert copy failed for %s: %s", slug, e)

            # Copy the Forgejo registry pull secret so the pod can pull the
            # runtime image from the private OCI registry.
            try:
                await self._k8s.copy_secret(
                    source_namespace=self._settings.system_namespace,
                    source_name=self._settings.registry_pull_secret,
                    target_namespace=namespace,
                )
            except Exception as e:
                logger.warning("registry pull-secret copy failed for %s: %s", slug, e)

            # A headless batch Agent Runtime is DISPOSABLE: no access token
            # (nothing is exposed) and NO PVC (an ephemeral emptyDir holds the
            # working copy) so a spawned agent never leaves a Longhorn volume
            # behind. Everything else (namespace, guardrails, keys) is shared.
            # Model pods are also disposable-storage: the artifact is pulled
            # at startup, so no PVC (and nothing exposed needs a token).
            if not cfg.is_batch_agent and not is_model:
                await self._k8s.apply_secret(
                    namespace=namespace,
                    name=names.workspace_token_secret_name(slug),
                    string_data={"WORKSPACE_ACCESS_TOKEN": token},
                    labels=labels,
                )
                await self._k8s.create_pvc(
                    namespace=namespace,
                    name=names.workspace_app_name(slug),
                    storage_gb=cfg.storage_gb,
                    labels=labels,
                )

            # Package requirements ConfigMap.
            if cfg.package_requirements:
                req_lines = [
                    f"{r.name}{'==' + r.version if r.version else ''}"
                    for r in cfg.package_requirements
                ]
                await self._k8s.apply_configmap(
                    namespace=namespace,
                    name=names.workspace_packages_cm_name(slug),
                    data={"requirements.txt": "\n".join(req_lines) + "\n"},
                    labels=labels,
                )

            # Per-instance user-bound lake credential (decision 8): injected
            # as env so notebook queries run AS the owner and Shield applies
            # per-user policies. Revoked on delete, rotated on resume.
            # Model pods serve a frozen artifact — no lake or gateway access.
            if cfg.headless_service_account_id is not None:
                # D12: the pod runs AS the Workspace service account — its sealed key, no owner key.
                lake_key, lake_key_id = self._headless_lake_key(cfg.headless_service_account_id, slug, cfg.workspace_ref), None
                self._repo.update_workspace_headless_sa(workspace.id, cfg.headless_service_account_id)
            else:
                lake_key, lake_key_id = ("", None) if is_model else \
                    self._mint_lake_credential(
                        owner_id, slug, cfg.lake_tables,
                        _project_scope(cfg.project_clone_url)[1]
                        if cfg.runtime_slug in DEPLOY_KEY_CONTAINERS else None)
            if lake_key_id is not None:
                self._repo.update_workspace_lake_key(workspace.id, lake_key_id)

            # Per-instance Model Gateway key (WS 29c90b93): same lifecycle,
            # injected as the OpenAI/Anthropic env so model access is
            # zero-setup inside the container.
            # Headless agents get an AGENT-TIER key (tighter TPM/RPM — Model
            # Gateway Decision 9) so a runaway unattended loop is contained.
            model_key, model_key_id = ("", None) if is_model else \
                await self._mint_model_key(
                    owner_id=owner_id, owner_name="", slug=slug,
                    workspace_id=workspace.id,
                    key_type=("agent" if cfg.is_batch_agent else "instance"))
            if model_key_id is not None:
                self._repo.update_workspace_model_key(workspace.id, model_key_id)

            # Hierarchical env-var injection (WS 2e20b90c): resolve admin vars
            # for this instance's workspace/project, write the per-instance
            # ConfigMap (plain) + Secret (secret), mount via envFrom. System
            # vars stay explicit env so they win structurally.
            ws_scope, project_ref = _project_scope(cfg.project_clone_url)
            if project_ref:
                self._repo.update_workspace_project_ref(workspace.id, project_ref)
            # A Project-less Agent pod carries its Workspace scope explicitly
            # (fc2ee8af D2); it wins over the clone-URL-derived org.
            if cfg.workspace_ref:
                ws_scope = cfg.workspace_ref
                self._repo.update_workspace_workspace_ref(workspace.id, cfg.workspace_ref)

            # Instance-bound serving token (spec fb278c86 phase 3). Model
            # pods never get one — a served model calling models would be
            # recursion, and its env is the artifact pull contract.
            serving_token, serving_token_id = ("", None) if is_model else \
                await self._mint_serving_token(
                    owner_id=owner_id, slug=slug, workspace_id=workspace.id,
                    workspace_org=ws_scope)
            if serving_token_id is not None:
                self._repo.update_workspace_serving_token(workspace.id, serving_token_id)

            pod_spec = self._build_pod_spec(
                cfg, slug=slug, token=token, lake_key=lake_key,
                model_key=model_key, serving_token=serving_token)
            cm_names, secret_names, injected = await self._apply_env_injection(
                namespace=namespace, slug=slug, workspace=ws_scope,
                project_ref=project_ref, labels=labels, system_env=pod_spec.env_vars)
            self._emit_injected(slug, workspace.id, owner_id, injected)
            secret_names = [*secret_names, *await self._apply_mcp_tokens(
                namespace=namespace, slug=slug, owner_id=owner_id, workspace_ref=ws_scope,
                labels=labels, runtime_type=("agent" if is_agent else "other"))]
            pod_spec = replace(
                pod_spec, env_from_configmaps=cm_names, env_from_secrets=secret_names,
                app_command=cfg.app_command, app_health_path=cfg.app_health_path,
                ingress_host=(ingress_host if is_app else None),
                tls_secret_name=app_tls_secret,
                ingress_middlewares=app_middleware,
                create_ingress=(not is_agent and not is_model),
                readiness_http_path=("/v2/health/ready" if is_model else None))

            if cfg.is_batch_agent:
                # Run-to-completion: mount the prompt as a file, then create a
                # k8s Job (restartPolicy Never, activeDeadlineSeconds = the
                # wall-clock budget). No Service, no Ingress, no readiness probe
                # — nothing is exposed; the pod runs the headless entrypoint and
                # exits. The reconciler captures the result + terminates it.
                await self._k8s.apply_configmap(
                    namespace=namespace,
                    name=names.workspace_app_name(slug) + "-agent-prompt",
                    data={"prompt.txt": cfg.agent_prompt or ""},
                    labels=labels,
                )
                await self._k8s.create_agent_job(
                    namespace=namespace,
                    spec=pod_spec,
                    timeout_seconds=cfg.agent_timeout_seconds,
                    prompt_cm_name=names.workspace_app_name(slug) + "-agent-prompt",
                    prompt_mount_dir=_AGENT_PROMPT_DIR,
                    labels=labels,
                )
                # Row carries the batch-agent state; status READY = "running"
                # so it counts against max_agent_runtimes and lists show it.
                self._repo.update_agent_run_state(
                    workspace.id, "pending",
                    timeout_seconds=cfg.agent_timeout_seconds,
                    reaction_id=cfg.reaction_id,
                    correlation_id=cfg.correlation_id,
                    hibernate_on_completion=cfg.hibernate_on_completion,
                    started=True,
                )
                self._repo.update_workspace_status(
                    workspace.id, WorkspaceStatus.READY,
                    status_message="Agent run in progress",
                )
            else:
                await self._k8s.create_workspace_workload(
                    namespace=namespace,
                    spec=pod_spec,
                    labels=labels,
                    # Model pods have no PVC — workspace-data becomes emptyDir.
                    pvc_name=(None if is_model else names.workspace_app_name(slug)),
                    # Only development runtimes run a usable sshd; skip the
                    # NodePort for apps/agents/models (was a dead port).
                    create_ssh_service=(cfg.runtime_type == "development"),
                )
                # Update DB with resolved ingress host (may differ if defaults changed).
                self._repo.update_workspace_status(
                    workspace.id,
                    WorkspaceStatus.PROVISIONING,
                    status_message="Workload created; pulling image",
                    ingress_host=ingress_host,
                )
        except Exception as e:
            logger.exception("Workspace create failed for slug=%s", slug)
            self._repo.update_workspace_status(
                workspace.id,
                WorkspaceStatus.ERROR,
                status_message=f"Provisioning failed: {e}",
            )
            # Best-effort cleanup so a failed create doesn't leave orphans.
            await self._safe_cleanup_namespace(namespace)
            raise

        refreshed = self._repo.get_workspace(workspace.id)
        return refreshed or workspace

    async def stop_workspace(self, workspace_id: UUID, actor_id: UUID) -> None:
        """Tear down Deployment/Services/Ingress, keep the PVC."""
        workspace = self._repo.get_workspace(workspace_id)
        if workspace is None:
            raise ValueError("Workspace not found")
        if workspace.locked:
            raise ValueError("Workspace is locked")
        if self._being_transferred(workspace):
            raise ValueError(BEING_TRANSFERRED)

        self._repo.update_workspace_status(
            workspace_id, WorkspaceStatus.STOPPING,
            status_message="Tearing down workload",
            clear_terminated_at=True,  # in use again after a failed deletion
        )
        try:
            await self._k8s.delete_workspace_workload(workspace.namespace, workspace.slug)
            # Catalyst Agents D7: no process uses the MCP tokens while hibernated — drop them from etcd.
            try:
                await self._k8s.delete_secret(workspace.namespace, names.workspace_mcp_secret_name(workspace.slug))
            except Exception as e:  # pragma: no cover - best-effort hygiene
                logger.warning("mcp token Secret not deleted on stop for %s: %s", workspace.slug, e)
        except Exception as e:
            logger.exception("Workspace stop failed for slug=%s", workspace.slug)
            self._repo.update_workspace_status(
                workspace_id, WorkspaceStatus.ERROR,
                status_message=f"Stop failed: {e}",
            )
            raise

        await self._finish_stop(workspace)
        self._repo.log_audit(
            action="workspace.stop",
            actor_id=actor_id,
            workspace_id=workspace_id,
        )

    async def _finish_stop(self, workspace: Workspace) -> None:
        """The workload is gone: revoke its credentials and record it stopped."""
        # Revoke the lake key too (CAT-381). Its id stays on the row: resume
        # revokes it again, which covers a revoke that failed here.
        self._revoke_lake_credential(getattr(workspace, "lake_key_id", None))

        # Revoke the Model Gateway key on hibernate (WS 29c90b93 ac-2): a
        # hibernated instance's key must stop working. Resume mints a fresh
        # one. Cleared so resume's revoke is a no-op, but only once it is known
        # to be revoked: a resume or a change of owner then tries again.
        if await self._revoke_model_key(getattr(workspace, "model_key_id", None)):
            self._repo.update_workspace_model_key(workspace.id, None)

        self._repo.update_workspace_status(
            workspace.id, WorkspaceStatus.STOPPED,
            status_message=None, stopped_at_now=True,
        )

    async def _ensure_runtime_pvc(self, workspace: Workspace, labels: dict) -> bool:
        """Recreate a persistent agent's PVC if it vanished while hibernated
        (D4: the PV is a working copy). Returns True when a claim was created."""
        name = names.workspace_app_name(workspace.slug)
        if await self._k8s.pvc_exists(workspace.namespace, name):
            return False
        logger.warning("PVC %s/%s missing on resume of agent %s; recreating empty (%dGi)",
                       workspace.namespace, name, workspace.slug, int(workspace.storage_gb))
        await self._k8s.create_pvc(namespace=workspace.namespace, name=name,
                                   storage_gb=int(workspace.storage_gb), labels=labels)
        return True

    async def start_workspace(self, workspace_id: UUID, actor_id: UUID,
                              expected_owner_id: Optional[UUID] = None) -> Workspace:
        """Recreate workload against the retained PVC using current DB config.

        The credentials minted here are the owner's, so the start is claimed
        for the owner that was read: it loses to a change of owner (CAT-399).
        ``expected_owner_id`` is the owner the caller was authorized against."""
        workspace = self._repo.get_workspace(workspace_id)
        if workspace is None:
            raise ValueError("Workspace not found")
        if expected_owner_id is not None and workspace.owner_id != expected_owner_id:
            raise ValueError(OWNER_CHANGED)
        if workspace.status not in (WorkspaceStatus.STOPPED, WorkspaceStatus.ERROR):
            raise ValueError(
                f"Cannot start workspace in status {workspace.status.value}"
            )

        # Resolve the workspace's current runtime/package/repo configs.
        runtime = self._repo.get_runtime(workspace.runtime_id)
        if runtime is not None:
            refuse_if_retired(runtime.slug)
        if runtime is None or runtime.status.value != "ready":
            raise ValueError("Workspace runtime is no longer available")

        pkg_reqs: list[PackageRequirement] = []
        if workspace.package_id:
            pkg = self._repo.get_package(workspace.package_id)
            pkg_reqs = pkg.requirements if pkg else []

        _wtype = str(getattr(workspace.type, "value", workspace.type) or "development")
        cfg = ResolvedWorkspaceConfig(
            slug=workspace.slug,
            name=workspace.name,
            description=workspace.description,
            runtime_id=runtime.id,
            runtime_slug=runtime.slug,
            runtime_image=runtime.image,
            # Apps re-serve on their stored app port; dev keeps the Container port.
            runtime_app_port=int(workspace.app_port or runtime.app_port),
            package_id=workspace.package_id,
            package_name=None,
            package_requirements=pkg_reqs,
            template_id=workspace.template_id,
            cpus=float(workspace.cpus),
            memory_mb=int(workspace.memory_mb),
            storage_gb=int(workspace.storage_gb),
            runtime_type=_wtype,
            subdomain=workspace.subdomain,
            app_command=workspace.app_command,
            app_port=workspace.app_port,
            app_health_path=workspace.app_health_path,
            access_tier=str(getattr(workspace.access_tier, "value",
                                    workspace.access_tier) or "workspace"),
            config_source=workspace.config_source,
            lake_tables=await self._lake_tables_on_start(workspace, runtime.slug),
            protocol_port=workspace.protocol_port,
            always_on=bool(getattr(workspace, "always_on", False)),
            idle_timeout_minutes=int(getattr(workspace, "idle_timeout_minutes", 30) or 30),
            token_quota_monthly=getattr(workspace, "token_quota_monthly", None),
            headless_service_account_id=getattr(workspace, "headless_service_account_id", None),
        )

        # started_at_now resets the provisioning-deadline baseline: without
        # it the deadline would measure from the PREVIOUS start (hours/days
        # ago) during the STARTING window and could flip a healthy resume to
        # ERROR.
        if not self._repo.claim_workspace_start(workspace_id, workspace.owner_id):
            raise ValueError(OWNER_CHANGED)

        # Decrypt the original token (best effort) so the restarted pod keeps
        # the same URL auth. The encrypted token lives in compute_workspaces
        # .access_token_enc, which isn't exposed on the Pydantic model — we
        # pull it directly via a cursor. Fall back to a fresh bootstrap
        # token if decryption fails.
        try:
            token = _decrypt_token(
                self._read_access_token_enc(workspace_id),
                self._settings.token_encryption_key,
            )
        except Exception:
            token = self._mint_bootstrap_token()

        try:
            _pref = workspace.project_ref or ""
            _org = _pref.split("/", 1)[0] if _pref else None
            _proj = _pref.split("/", 1)[1] if "/" in _pref else None
            labels = names.runtime_labels(
                workspace.slug,
                runtime_id=str(workspace.id),
                runtime_type=getattr(workspace.type, "value", workspace.type),
                workspace=_org,
                project=_proj,
            )
            await self._k8s.ensure_namespace(workspace.namespace, labels=labels)
            try:
                await self._k8s.copy_secret(
                    source_namespace=self._settings.system_namespace,
                    source_name=self._settings.tls_secret_name,
                    target_namespace=workspace.namespace,
                )
            except Exception as e:
                logger.warning("copy_secret on restart failed for %s: %s",
                               workspace.slug, e)
            if _wtype == "application" and workspace.subdomain:
                try:
                    await self._k8s.copy_secret(
                        source_namespace=self._settings.system_namespace,
                        source_name=self._settings.apps_tls_secret_name,
                        target_namespace=workspace.namespace,
                    )
                except Exception as e:
                    logger.warning("app cert copy on restart failed for %s: %s",
                                   workspace.slug, e)
            try:
                await self._k8s.copy_secret(
                    source_namespace=self._settings.system_namespace,
                    source_name=self._settings.registry_pull_secret,
                    target_namespace=workspace.namespace,
                )
            except Exception as e:
                logger.warning("registry pull-secret copy on restart failed for %s: %s",
                               workspace.slug, e)
            await self._k8s.apply_secret(
                namespace=workspace.namespace,
                name=names.workspace_token_secret_name(workspace.slug),
                string_data={"WORKSPACE_ACCESS_TOKEN": token},
                labels=labels,
            )
            if cfg.package_requirements:
                req_lines = [
                    f"{r.name}{'==' + r.version if r.version else ''}"
                    for r in cfg.package_requirements
                ]
                await self._k8s.apply_configmap(
                    namespace=workspace.namespace,
                    name=names.workspace_packages_cm_name(workspace.slug),
                    data={"requirements.txt": "\n".join(req_lines) + "\n"},
                    labels=labels,
                )
            if cfg.lake_tables is not None:
                self._repo.update_workspace_lake_tables(workspace.id, cfg.lake_tables)
            # Rotate the lake credential on resume (decision 8): the
            # pre-hibernate key is revoked and a fresh one injected.
            self._revoke_lake_credential(getattr(workspace, "lake_key_id", None))
            if getattr(workspace, "headless_service_account_id", None):
                lake_key, lake_key_id = self._headless_lake_key(workspace.headless_service_account_id, workspace.slug,
                                                                getattr(workspace, "workspace_ref", None)), None
            else:
                lake_key, lake_key_id = self._mint_lake_credential(
                    workspace.owner_id, workspace.slug, cfg.lake_tables,
                    workspace.project_ref if runtime.slug in DEPLOY_KEY_CONTAINERS else None)
            # a headless pod records no instance key (the revoked pre-hibernate id must not linger)
            self._repo.update_workspace_lake_key(workspace.id, lake_key_id)

            # Rotate the Model Gateway key on resume (WS 29c90b93): revoke the
            # pre-hibernate key and mint a fresh one.
            await self._revoke_model_key(getattr(workspace, "model_key_id", None))
            model_key, model_key_id = await self._mint_model_key(
                owner_id=workspace.owner_id, owner_name="", slug=workspace.slug,
                workspace_id=workspace.id)
            self._repo.update_workspace_model_key(workspace.id, model_key_id)

            # Rotate the per-instance env-var ConfigMap/Secret on resume so an
            # edit made while hibernated takes effect now (WS 2e20b90c).
            project_ref = self._repo.get_workspace_project_ref(workspace_id)
            ws_scope = (getattr(workspace, "workspace_ref", None)
                        or (project_ref.split("/")[0] if project_ref else None))

            # Rotate the serving token on resume (spec fb278c86 phase 3).
            await self._revoke_serving_token(
                str(getattr(workspace, "serving_token_id", None) or "") or None)
            serving_token, serving_token_id = ("", None) if _wtype == "model" else \
                await self._mint_serving_token(
                    owner_id=workspace.owner_id, slug=workspace.slug,
                    workspace_id=workspace.id, workspace_org=ws_scope)
            self._repo.update_workspace_serving_token(workspace.id, serving_token_id)

            pod_spec = self._build_pod_spec(
                cfg, slug=workspace.slug, token=token, lake_key=lake_key,
                model_key=model_key, serving_token=serving_token)
            git_rekey = await self._git_rekey_container(workspace, _wtype)
            if git_rekey is not None:
                pod_spec = replace(
                    pod_spec, init_containers=[*pod_spec.init_containers, git_rekey])
            cm_names, secret_names, injected = await self._apply_env_injection(
                namespace=workspace.namespace, slug=workspace.slug, workspace=ws_scope,
                project_ref=project_ref, labels=labels, system_env=pod_spec.env_vars)
            self._emit_injected(workspace.slug, workspace.id, workspace.owner_id, injected)
            secret_names = [*secret_names, *await self._apply_mcp_tokens(
                namespace=workspace.namespace, slug=workspace.slug, owner_id=workspace.owner_id,
                workspace_ref=ws_scope, labels=labels, runtime_type=_wtype)]
            _resume_is_app = _wtype == "application" and bool(workspace.subdomain)
            pod_spec = replace(
                pod_spec, env_from_configmaps=cm_names, env_from_secrets=secret_names,
                app_command=cfg.app_command, app_health_path=cfg.app_health_path,
                ingress_host=(workspace.ingress_host if _resume_is_app else None),
                tls_secret_name=(self._settings.apps_tls_secret_name if _resume_is_app else None),
                ingress_middlewares=(self._app_middleware(cfg.access_tier)
                                     if _resume_is_app else None),
                create_ingress=(_wtype != "agent"))
            # The PV is a working copy (Catalyst Agents D4): a PVC lost while
            # hibernated (deleted, reclaimed) is recreated empty so the resume
            # cannot wedge on "persistentvolumeclaim not found"; the control
            # plane rebuilds what the pod needs from its records. Idempotent
            # (an existing claim is left untouched).
            if _wtype == "agent":
                await self._ensure_runtime_pvc(workspace, labels)
            # A Runtime in error usually still has its workload (it crash-loops),
            # and creating it again would be refused as already existing after
            # the credentials it runs with were revoked above (CAT-415). The
            # volume is kept.
            if workspace.status == WorkspaceStatus.ERROR:
                await self._k8s.delete_workspace_workload(workspace.namespace, workspace.slug)
            await self._k8s.create_workspace_workload(
                namespace=workspace.namespace,
                spec=pod_spec,
                labels=labels,
                pvc_name=names.workspace_app_name(workspace.slug),
                create_ssh_service=(_wtype == "development"),
                # Re-request the previous node port so the SSH endpoint stays
                # stable across hibernate/resume (falls back if taken).
                ssh_nodeport=(workspace.ssh_nodeport
                              if _wtype == "development" else None),
            )
            if _wtype == "development":
                # Re-assert the isolation policy with the SSH allowance so
                # namespaces provisioned before SSH shipped heal on resume.
                try:
                    await self._k8s.apply_network_policy(
                        workspace.namespace, labels=labels, allow_ssh=True)
                except Exception as e:
                    logger.warning("ssh network policy re-apply for %s: %s",
                                   workspace.slug, e)
        except Exception as e:
            logger.exception("Workspace start failed for slug=%s", workspace.slug)
            self._repo.update_workspace_status(
                workspace_id, WorkspaceStatus.ERROR,
                status_message=f"Start failed: {e}",
            )
            raise

        self._repo.update_workspace_status(
            workspace_id, WorkspaceStatus.PROVISIONING,
            status_message="Workload recreated", started_at_now=True,
        )
        self._repo.log_audit(
            action="workspace.start",
            actor_id=actor_id,
            workspace_id=workspace_id,
        )
        refreshed = self._repo.get_workspace(workspace_id)
        assert refreshed is not None
        return refreshed

    async def reapply_workspace_deployment(self, workspace_id: UUID, actor_id: UUID) -> Workspace:
        """Re-render and re-apply a live Runtime's workload from its DB row.

        Used after run settings / sizing change (WS ba749f67). Reuses the
        resume path verbatim — tear down the workload (PVC retained), then
        ``start_workspace`` rebuilds the pod spec (command, port, readiness
        probe, resources, Service/Ingress) from the updated row — so there is
        exactly one render path and nothing can drift between them.
        """
        before = self._repo.get_workspace(workspace_id)
        await self.stop_workspace(workspace_id, actor_id)
        return await self.start_workspace(
            workspace_id, actor_id, expected_owner_id=getattr(before, "owner_id", None))

    # ------------------------------------------------------------------
    # Change of owner (CAT-399)
    # ------------------------------------------------------------------

    async def _git_rekey_container(self, workspace: Workspace,
                                   wtype: str) -> Optional[InitContainerSpec]:
        """The clone on the volume keeps the Git credential it was made with.
        Once an application has changed owner, every start replaces it with a
        read-only token of the present owner's, or with none when that cannot be minted
        (deploys then fail at the fetch instead of using the former owner's).

        The remote is written from the row, never read from the volume: the
        former owner's code could have pointed it at another host."""
        if wtype != "application" or not workspace.project_ref:
            return None
        email = self._repo.transferred_to(workspace.id)
        if not email:
            return None
        from core.compute.forgejo_authz import forgejo_username_for
        from services.compute.clone_token import _mint_for

        username = forgejo_username_for(email)
        token = await _mint_for(username, email) if username else None
        credential = f"oauth2:{token}@" if token else ""
        url = (f"https://{credential}{self._settings.forgejo_public_host}/"
               f"{workspace.project_ref}.git")
        return InitContainerSpec(
            name="rekey-git",
            image="alpine/git:latest",
            command=["sh", "-c", (
                "cd /home/workspace && [ -d .git ] || exit 0; "
                "git config --global --add safe.directory /home/workspace; "
                f"{{ git remote set-url origin {shlex.quote(url)} || "
                f"git remote add origin {shlex.quote(url)}; }} && "
                "chown 1000:1000 .git/config")],
            volume_mounts=[("workspace-data", "/home/workspace")],
        )

    def _being_transferred(self, workspace: Workspace) -> bool:
        if (workspace.status != WorkspaceStatus.STOPPING
                or workspace.status_message != TRANSFER_MESSAGE):
            return False
        return (self._repo.get_transfer(workspace.id) or {}).get("status") == "running"

    async def _take_down(self, workspace: Workspace, mine: Callable[[], None]) -> bool:
        """Remove the workload and wait until neither the Deployment nor a pod
        of it is left. An error of the cluster is tried again until the time is
        up. ``mine`` raises when the transfer is no longer this worker's: the
        workload could then be the new owner's."""
        deadline = time.monotonic() + TRANSFER_TEARDOWN_SECONDS
        asked = False
        while True:
            mine()
            try:
                if not asked:
                    await self._k8s.delete_workspace_workload(workspace.namespace, workspace.slug)
                    asked = True
                if (await self._k8s.read_workspace_deployment(
                        workspace.namespace, workspace.slug) is None
                        and await self._k8s.read_workspace_pod(
                            workspace.namespace, workspace.slug) is None):
                    await self._k8s.delete_secret(
                        workspace.namespace, names.workspace_mcp_secret_name(workspace.slug))
                    return True
            except Exception as e:
                logger.warning("transfer: teardown of %s, trying again: %s", workspace.slug, e)
                asked = False
            if time.monotonic() >= deadline:
                return False
            await asyncio.sleep(TRANSFER_POLL_SECONDS)

    async def transfer_workspace(self, workspace_id: UUID, transfer: dict[str, Any]) -> Workspace:
        """Give an application, claimed with ``claim_transfer``, to another
        person and leave it stopped. Every step can be repeated, so a transfer
        that was cut off is finished by calling this again.

        The pod runs with credentials of its owner: the lake key, the Model
        Gateway key and the serving token. So the order is: take it out of
        service, see the pod gone, see all three revoked, and only then change
        the owner. Nothing is minted here: the next start mints for the owner
        on the row, and only the new owner (or a super-admin) can start it.

        Raises :class:`TransferFailed` and leaves ending the transfer to the
        caller. The FORMER owner is then still on the row, and so are the ids
        of the credentials, so a retry or a start revokes them again. The
        workload was already asked to go, so its former status is never put
        back: ``stopped`` when it was seen gone, else ``error``, which the
        status refresh corrects from what the cluster says."""
        transfer_id = transfer["id"]

        def mine() -> None:
            if not self._repo.touch_transfer(workspace_id, transfer_id):
                raise TransferFailed("the application was changed during the transfer")

        mine()
        # Read after the claim: a start that finished just before it minted new ones.
        workspace = self._repo.get_workspace(workspace_id)
        if workspace is None:
            raise TransferFailed("the application no longer exists")
        if not await self._take_down(workspace, mine):
            raise TransferFailed("its container did not stop in time", WorkspaceStatus.ERROR)

        mine()
        lake = self._revoke_lake_credential(workspace.lake_key_id)
        model = await self._revoke_model_key(
            str(workspace.model_key_id) if workspace.model_key_id else None)
        serving = await self._revoke_serving_token(
            str(workspace.serving_token_id) if workspace.serving_token_id else None)
        if not (lake and model and serving):
            raise TransferFailed("the former owner's credentials could not all be revoked")
        token = _encrypt_token(self._mint_bootstrap_token(), self._settings.token_encryption_key)
        if not self._repo.complete_transfer(
                workspace_id, transfer_id, UUID(str(transfer["from"])),
                UUID(str(transfer["to"])), token):
            raise TransferFailed("the application was changed during the transfer")
        return self._repo.get_workspace(workspace_id) or workspace

    # ------------------------------------------------------------------
    # Workspace SSH access (authorized_keys sync)
    # ------------------------------------------------------------------

    async def sync_ssh_authorized_keys(self, workspace: Workspace) -> None:
        """Write the owner's registered SSH keys into the workspace pod.

        Exec-based (no image rebuild): writes ``~/.ssh/authorized_keys`` on
        the PVC-backed home dir, fixes the perms sshd's StrictModes checks,
        and unlocks the account for pubkey auth on PAM-less images. v1 scope:
        development runtimes, owner's keys only. An empty key list writes an
        empty file — i.e. revokes access.
        """
        wtype = str(getattr(workspace.type, "value", workspace.type) or "")
        if wtype != "development":
            return
        keys = self._repo.list_ssh_public_keys(workspace.owner_id)
        payload = base64.b64encode(
            build_authorized_keys(keys).encode("utf-8")).decode("ascii")
        # sh -c: the arg after the script becomes $0, the payload lands in $1.
        output = await self._k8s.exec_in_workspace(
            workspace.namespace, workspace.slug,
            ["sh", "-c", _SSH_KEY_SYNC_SCRIPT, "sync-ssh-keys", payload],
        )
        if "ok" not in (output or "") and not self._settings.dry_run:
            raise RuntimeError(f"ssh key sync script failed: {output!r}")
        logger.info("Synced %d SSH key(s) into workspace %s",
                    len(keys), workspace.slug)

    async def sync_ssh_keys_for_user(self, user_id: UUID) -> int:
        """Push the user's current key set to every running workspace they own.

        Fired after key add/delete so changes (especially revocations) reach
        running pods without a restart. Returns the number of workspaces
        synced; failures are logged per-workspace and never raised.
        """
        workspaces = self._repo.list_workspaces_for_user(user_id)
        synced = 0
        for ws in workspaces:
            wtype = str(getattr(ws.type, "value", ws.type) or "")
            if (ws.owner_id != user_id or wtype != "development"
                    or ws.status != WorkspaceStatus.READY):
                continue
            try:
                await self.sync_ssh_authorized_keys(ws)
                synced += 1
            except Exception:
                logger.warning("ssh key sync failed for %s", ws.slug,
                               exc_info=True)
        return synced

    # ------------------------------------------------------------------
    # Headless Agent Runtime lifecycle (spec 0caa3c5e P1)
    # ------------------------------------------------------------------

    _AGENT_TERMINAL = ("completed", "failed", "timeout")

    async def reconcile_agent_run(self, workspace: Workspace) -> Workspace:
        """Drive one batch Agent Runtime forward from its k8s Job state.

        pending → running (emit ``started``) → completed|failed|timeout
        (capture output, emit the terminal event, terminate/hibernate). Cheap
        and idempotent — safe to call every reconcile tick."""
        if workspace.agent_state in self._AGENT_TERMINAL:
            return workspace
        app_name = names.workspace_app_name(workspace.slug)
        status = await self._k8s.read_agent_job_status(workspace.namespace, app_name)
        phase = status.get("phase", "unknown")

        # First confirmed Running → emit the started transition once.
        if phase == "running" and workspace.agent_state == "pending":
            self._repo.update_agent_run_state(workspace.id, "running")
            self._emit_agent_event("started", workspace)
            return self._repo.get_workspace(workspace.id) or workspace

        if phase in self._AGENT_TERMINAL:
            return await self.finalize_agent_run(
                workspace, phase,
                exit_code=status.get("exit_code"),
                output=status.get("message") or "")

        # The Job vanished before we captured a terminal state (e.g. TTL GC or a
        # manual delete). Record it as failed so the row doesn't hang "running".
        if phase == "missing" and workspace.agent_state in ("pending", "running"):
            return await self.finalize_agent_run(
                workspace, "failed", exit_code=None,
                output="agent Job not found in cluster")
        return workspace

    def _emit_agent_event(self, verb: str, ws: Workspace,
                          *, exit_code: Optional[int] = None,
                          duration_seconds: Optional[float] = None) -> None:
        """Emit ``compute.runtime.<verb>`` for an agent run, carrying the
        Reaction passthrough ids + outcome (spec 0caa3c5e P1 · ticket 3)."""
        from core.event_publishers import publish_runtime_event
        data: dict[str, Any] = {
            "runtime_id": str(ws.runtime_id),
            "reaction_id": ws.agent_reaction_id,
            "correlation_id": ws.agent_correlation_id,
        }
        if exit_code is not None:
            data["exit_code"] = exit_code
        if duration_seconds is not None:
            data["duration_seconds"] = round(duration_seconds, 3)
        publish_runtime_event(
            verb, ws.slug, str(ws.id), runtime=ws, runtime_type="agent",
            user_id=str(ws.owner_id), data=data)

    async def finalize_agent_run(
        self, workspace: Workspace, state: str,
        *, exit_code: Optional[int], output: str,
    ) -> Workspace:
        """Record a terminal agent run, emit its event, and dispose of it.

        Output + exit code are persisted on the row BEFORE teardown so the
        result stays retrievable (P2 loop). Default disposition is TERMINATE
        (delete the namespace); ``hibernate_on_completion`` keeps the row +
        namespace and just stops the Job."""
        from datetime import datetime, timezone

        # Idempotent: another tick may have finalized already.
        fresh = self._repo.get_workspace(workspace.id) or workspace
        if fresh.agent_state in self._AGENT_TERMINAL:
            return fresh

        self._repo.update_agent_run_state(
            workspace.id, state, exit_code=exit_code,
            output=(output or "")[:65_535], finished=True)
        recorded = self._repo.get_workspace(workspace.id) or fresh

        duration = None
        if recorded.agent_started_at:
            end = recorded.agent_finished_at or datetime.now(timezone.utc)
            duration = (end - recorded.agent_started_at).total_seconds()
        self._emit_agent_event(state, recorded, exit_code=exit_code,
                               duration_seconds=duration)

        # Result loop (spec 0caa3c5e P2): publish the outcome to agents:results
        # carrying the SOURCE correlation_id so it can match the next Reaction
        # (cascades). Always emitted so the result is queryable in the event log.
        try:
            from core.event_publishers import publish_agent_result
            publish_agent_result(
                recorded.slug, str(recorded.id),
                correlation_id=(recorded.agent_correlation_id or str(recorded.id)),
                reaction_id=recorded.agent_reaction_id,
                state=state, exit_code=exit_code,
                output=recorded.agent_output or "")
        except Exception as e:
            logger.warning("agent result publish for %s failed: %s", recorded.slug, e)

        try:
            if workspace.agent_hibernate_on_completion:
                # Keep the row + namespace; just free the compute.
                await self._k8s.delete_agent_job(workspace.namespace,
                                                 names.workspace_app_name(workspace.slug))
                self._repo.update_workspace_status(
                    workspace.id, WorkspaceStatus.STOPPED,
                    status_message=f"Agent run {state} (hibernated)")
            else:
                # Terminate: revoke keys + delete the namespace. The row (with
                # its captured output) survives, marked TERMINATED.
                await self.delete_workspace(workspace.id, workspace.owner_id)
        except Exception as e:
            logger.warning("agent run teardown for %s failed: %s", workspace.slug, e)
        return self._repo.get_workspace(workspace.id) or recorded

    async def delete_workspace(self, workspace_id: UUID, actor_id: UUID) -> None:
        """Soft teardown: remove the workload but RETAIN the PVC/volume.

        The volume becomes an *orphaned volume* — visible on the Storage page
        and recoverable (Inspect / commit-and-push) — until the reconciler's
        orphaned-volume reaper hard-deletes it after ``orphan_retention_hours``
        (default 48h). ``terminated_at`` is stamped when the deletion is
        requested, so one that fails half-way is still reaped, and again when
        the row becomes ``terminated``. Use :meth:`purge_workspace`
        for an immediate hard delete (namespace + volume + row).

        An application's address is free for another one from the moment the
        row is ``terminated``, which is after its Ingress is gone (CAT-419).
        """
        workspace = self._repo.get_workspace(workspace_id)
        if workspace is None:
            raise ValueError("Workspace not found")
        if workspace.locked:
            raise ValueError("Workspace is locked")
        if self._being_transferred(workspace):
            raise ValueError(BEING_TRANSFERRED)
        if workspace.status == WorkspaceStatus.TERMINATED:
            return  # already deleted; another application may have its address

        # Revoke the instance-bound lake credential (decision 8).
        self._revoke_lake_credential(getattr(workspace, "lake_key_id", None))
        # Revoke the Model Gateway key (WS 29c90b93).
        await self._revoke_model_key(getattr(workspace, "model_key_id", None))
        # Revoke the instance-bound serving token (spec fb278c86 phase 3).
        await self._revoke_serving_token(
            str(getattr(workspace, "serving_token_id", None) or "") or None)
        # Drop every user's star for this Workload (spec e9523fa8 D15). Done
        # here rather than in an event consumer because this is the single
        # choke point EVERY delete path goes through — the route, the
        # reconciler and the reaper all land here — so there is no delivery
        # window in which a star outlives its Workload.
        self._purge_favorites(workspace_id)

        self._repo.update_workspace_status(
            workspace_id, WorkspaceStatus.TERMINATING,
            status_message="Removing workload (retaining volume)",
            terminated_at_now=True,
        )
        # Best-effort teardown of the per-instance env-var objects (WS 2e20b90c).
        # The PVC is deliberately left in place — that IS the retained volume.
        try:
            await self._k8s.delete_configmap(
                workspace.namespace, names.workspace_envvars_cm_name(workspace.slug))
            await self._k8s.delete_secret(
                workspace.namespace, names.workspace_envvars_secret_name(workspace.slug))
        except Exception as e:
            logger.warning("env-var teardown failed for %s: %s", workspace.slug, e)

        try:
            # Tear down Deployment/Services/Ingress but keep the PVC (the same
            # primitive hibernation uses), so the volume's data survives for the
            # retention window and can be inspected/recovered before the reaper.
            await self._k8s.delete_workspace_workload(
                workspace.namespace, workspace.slug)
        except Exception as e:
            logger.exception("Workspace delete failed for slug=%s", workspace.slug)
            self._repo.update_workspace_status(
                workspace_id, WorkspaceStatus.ERROR,
                status_message=f"Delete failed: {e}",
                terminated_at_now=True,
            )
            raise

        self._repo.update_workspace_status(
            workspace_id, WorkspaceStatus.TERMINATED,
            status_message="Volume retained (orphaned) — pending reap",
            terminated_at_now=True,
        )
        self._repo.log_audit(
            action="workspace.delete",
            actor_id=actor_id,
            workspace_id=workspace_id,
        )

    async def purge_workspace(self, workspace_id: UUID,
                              actor_id: Optional[UUID] = None) -> None:
        """Hard delete: remove the entire namespace (PVC + Longhorn volume) and
        the DB row. Used by the orphaned-volume reaper and the Storage page's
        clear / reap-now actions. Idempotent: a missing namespace is tolerated.
        """
        workspace = self._repo.get_workspace(workspace_id)
        if workspace is None:
            return
        try:
            await self._k8s.delete_namespace(workspace.namespace)
        except Exception as e:
            logger.warning("purge: delete_namespace(%s) failed: %s",
                           workspace.namespace, e)
        self._purge_favorites(workspace_id)
        self._repo.delete_workspace_row(workspace_id)
        logger.info("purged orphaned volume for %s (workspace %s)",
                    workspace.slug, workspace_id)

    # ------------------------------------------------------------------
    # Status reconciliation (called periodically or on-demand)
    # ------------------------------------------------------------------

    async def refresh_workspace_runtime_status(self, workspace_id: UUID) -> Workspace:
        """Reconcile DB status with current k8s state for a single workspace.

        Also surfaces a fine-grained ``provision_phase`` into
        ``annotations`` so the UI can display what's actually happening
        during the provisioning window (pulling / installing libraries /
        cloning repo / starting).

        Intended to be cheap and idempotent so it can run in a poll loop or
        be triggered on GET.
        """
        workspace = self._repo.get_workspace(workspace_id)
        if workspace is None:
            raise ValueError("Workspace not found")

        # Headless batch Agent Runtimes run as a Job, not a Deployment — the
        # Deployment-based reconciliation below would wrongly flip them to
        # STOPPED. They are driven by :meth:`reconcile_agent_run` instead.
        if workspace.agent_state is not None:
            return workspace

        # A change of owner is taking it down (CAT-399); it ends by itself, or
        # is finished by services/compute/runtime_transfer.resume_interrupted.
        if self._being_transferred(workspace):
            return workspace

        # Terminal-ish states: don't touch. ERROR is intentionally NOT here
        # so that a workspace that was flagged crashed can recover to READY
        # automatically once its pod heals (e.g. after a runtime image
        # rebuild that fixed the crash).
        if workspace.status in (
            WorkspaceStatus.TERMINATED, WorkspaceStatus.STOPPED,
        ):
            return workspace

        _provisioning_states = (
            WorkspaceStatus.PENDING,
            WorkspaceStatus.PROVISIONING,
            WorkspaceStatus.STARTING,
        )

        dep = await self._k8s.read_workspace_deployment(workspace.namespace, workspace.slug)
        if dep is None:
            if workspace.status in _provisioning_states:
                # Mid-create window or a transient API read miss. Flipping to
                # STOPPED here permanently wedges the runtime (STOPPED is in
                # the reconcile skip list), so give provisioning its full
                # deadline before declaring the workload lost.
                if self._provisioning_deadline_exceeded(workspace):
                    self._repo.update_workspace_status(
                        workspace_id, WorkspaceStatus.ERROR,
                        status_message=(
                            "Workload not found in cluster after "
                            f"{self._settings.provisioning_deadline_seconds}s "
                            "of provisioning"
                        ),
                    )
                    self._repo.set_provision_phase(workspace_id, None)
                    self._emit_application_transition(
                        workspace, WorkspaceStatus.ERROR,
                        "Workload not found in cluster after provisioning")
                    return self._repo.get_workspace(workspace_id) or workspace
                return workspace
            if is_deleted(workspace):
                # A deletion that failed or was cut off after the Deployment went.
                return await self._finish_deletion(workspace)
            if workspace.status == WorkspaceStatus.STOPPING:
                # A stop between its two halves, or one that was cut off there
                # and left the credentials valid.
                if _younger_than(workspace.updated_at, CUT_OFF_SECONDS):
                    return workspace
                await self._finish_stop(workspace)
                return self._repo.get_workspace(workspace_id) or workspace
            # Deployment missing but row thinks we're active — flip to stopped.
            if workspace.status != WorkspaceStatus.STOPPED:
                self._repo.update_workspace_status(
                    workspace_id, WorkspaceStatus.STOPPED,
                    status_message="Workload not found in cluster",
                )
                self._repo.set_provision_phase(workspace_id, None)
            return self._repo.get_workspace(workspace_id) or workspace

        if workspace.status == WorkspaceStatus.TERMINATING:
            # Still up because its deletion has not got to it, or was cut off
            # before. Its credentials are revoked: never "ready" again.
            if _younger_than(workspace.terminated_at, CUT_OFF_SECONDS):
                return workspace
            return await self._finish_deletion(workspace)

        ready_replicas = (getattr(dep.status, "ready_replicas", None) or 0)

        # Crash detection: if a workspace was Ready but its pod is now
        # crash-looping, flip to Error so the UI stops advertising an "Open"
        # button that routes to a 503. We detect it from the pod's main
        # container state rather than waiting for the deployment condition,
        # which would take ~5 min of back-off before reporting unavailable.
        if (
            ready_replicas == 0
            and workspace.status in (
                WorkspaceStatus.READY,
                WorkspaceStatus.STARTING,
                # First boot too: a runtime that crash-loops before ever
                # becoming ready used to sit in `provisioning` forever
                # because this gate excluded it.
                WorkspaceStatus.PENDING,
                WorkspaceStatus.PROVISIONING,
            )
        ):
            try:
                crash = await self._detect_pod_crash(
                    workspace.namespace, workspace.slug,
                )
            except Exception as e:
                logger.debug("crash detection(%s): %s", workspace.slug, e)
                crash = None
            if crash:
                self._repo.update_workspace_status(
                    workspace_id, WorkspaceStatus.ERROR,
                    status_message=f"Workspace container crashed: {crash}",
                )
                self._repo.set_provision_phase(workspace_id, None)
                self._emit_application_transition(
                    workspace, WorkspaceStatus.ERROR, f"The container crashed: {crash}")
                refreshed = self._repo.get_workspace(workspace_id)
                return refreshed or workspace

        if ready_replicas > 0 and workspace.status != WorkspaceStatus.READY:
            ssh_port = await self._k8s.read_ssh_nodeport(workspace.namespace, workspace.slug)
            self._repo.update_workspace_status(
                workspace_id, WorkspaceStatus.READY,
                clear_status_message=True,
                ssh_nodeport=ssh_port,
                ready_at_now=True,
                clear_terminated_at=True,  # it serves: a failed deletion is void
            )
            self._repo.set_provision_phase(workspace_id, None)
            self._emit_application_transition(workspace, WorkspaceStatus.READY)
            # Sync the owner's SSH keys into the pod. Covers first provision,
            # resume, and crash-recovery back to READY; also re-fixes home-dir
            # perms if fsGroup re-applied group-write on pod start. Fail-soft:
            # SSH is an add-on, never a reason to block readiness.
            try:
                await self.sync_ssh_authorized_keys(workspace)
            except Exception:
                logger.warning("ssh key sync failed for %s",
                               workspace.slug, exc_info=True)
            # Readiness was the one lifecycle transition with no event —
            # SSE consumers (Event Hub console, portal live views) could see
            # created/hibernated/deleted but never "it's up". Fail-safe.
            try:
                from core import event_publishers
                event_publishers.publish_runtime_event(
                    "ready", workspace.slug, workspace.id, runtime=workspace,
                    runtime_type=getattr(workspace, "type", "development"),
                )
            except Exception:
                logger.debug("ready event publish failed for %s",
                             workspace.slug, exc_info=True)
            # Record provisioning time: pod-ready minus create. Use the
            # workspace's created_at since last_started_at is only set on
            # explicit restarts.
            try:
                elapsed = (
                    (workspace.last_started_at or workspace.created_at)
                    .astimezone()
                    .timestamp()
                )
                from datetime import datetime, timezone
                now = datetime.now(timezone.utc).timestamp()
                record_provisioning_duration(now - elapsed)
            except Exception:
                pass
        elif ready_replicas == 0 and workspace.status in _provisioning_states:
            # Still provisioning — figure out which sub-phase we're in and
            # record it on the row so the UI can show meaningful detail.
            # Gated on status so a ready workspace whose readiness briefly
            # flaps (e.g. jupyter restart) doesn't flip its phase back to
            # "pulling" while it's still displayed as Ready.
            try:
                phase = await self._derive_provision_phase(
                    workspace.namespace, workspace.slug,
                )
            except Exception as e:
                logger.debug("derive_provision_phase(%s): %s", workspace.slug, e)
                phase = None
            if phase is not None and phase != workspace.provision_phase:
                self._repo.set_provision_phase(workspace_id, phase)

            # Surface actionable stall causes (image pull failure, missing
            # config, unschedulable, volume mount failure) that container
            # statuses/events carry but the row never reflected.
            try:
                stall = await self._diagnose_provisioning_stall(
                    workspace.namespace, workspace.slug,
                )
            except Exception as e:
                logger.debug("diagnose_provisioning_stall(%s): %s",
                             workspace.slug, e)
                stall = None

            # The deadline is exempt while user-specified packages install —
            # that phase is legitimately unbounded (e.g. torch). Hung clones
            # and pulls stay covered.
            effective_phase = phase or workspace.provision_phase
            if (self._provisioning_deadline_exceeded(workspace)
                    and effective_phase != "installing_packages"):
                deadline = self._settings.provisioning_deadline_seconds
                message = (
                    f"Runtime did not become ready within {deadline}s"
                    + (f": {stall}" if stall else "")
                )
                self._repo.update_workspace_status(
                    workspace_id, WorkspaceStatus.ERROR,
                    status_message=message,
                )
                self._repo.set_provision_phase(workspace_id, None)
                self._emit_application_transition(workspace, WorkspaceStatus.ERROR, message)
            elif stall and stall != workspace.status_message:
                self._repo.update_workspace_status(
                    workspace_id, workspace.status, status_message=stall,
                )

        refreshed = self._repo.get_workspace(workspace_id)
        return refreshed or workspace

    async def _finish_deletion(self, workspace: Workspace) -> Workspace:
        """Record a deletion only once the whole workload is gone: the address
        is free from then on, so no Ingress of this one may be left."""
        await self._k8s.delete_workspace_workload(workspace.namespace, workspace.slug)
        self._repo.update_workspace_status(
            workspace.id, WorkspaceStatus.TERMINATED,
            status_message="Volume retained (orphaned) — pending reap",
        )
        return self._repo.get_workspace(workspace.id) or workspace

    def _emit_application_transition(
        self, before: Workspace, status: WorkspaceStatus, reason: str = "",
    ) -> None:
        """Publish ``compute.application.*`` for a status change this refresh
        just wrote (CAT-396). ``before`` is the row as it was.

        * first start reached ready      -> ``deployed`` (kind ``provision``)
        * never became ready             -> ``failed`` (step ``start``)
        * was ready, now in error        -> ``unhealthy``

        A resume, the start after a change of owner included, and a recovery
        from error publish nothing here: ``compute.runtime.ready`` already
        reports those. A start also passes through ``provisioning``, so what
        makes it the first is that it was never ready. Fail-safe.
        """
        try:
            if str(getattr(before.type, "value", before.type)) != "application":
                return
            starting = before.status in (WorkspaceStatus.PENDING, WorkspaceStatus.PROVISIONING)
            first_start = starting and before.ready_at is None
            if status == WorkspaceStatus.READY:
                if not first_start:
                    return
                verb, data = "deployed", {"kind": "provision"}
            elif status == WorkspaceStatus.ERROR:
                if before.status == WorkspaceStatus.READY:
                    verb, data = "unhealthy", {"reason": reason}
                elif starting or before.status == WorkspaceStatus.STARTING:
                    verb, data = "failed", {
                        "kind": "provision" if first_start else "start",
                        "step": "start", "reason": reason}
                else:
                    return
            else:
                return
            from core import event_publishers
            event_publishers.publish_application_event(verb, before, data=data)
        except Exception:
            logger.debug("application event publish failed for %s",
                         getattr(before, "slug", "?"), exc_info=True)

    async def runtime_health(self, namespace: str, slug: str) -> dict:
        """Structured health for a Runtime (v1.3 D10): readiness, restart count,
        and a plain-language crash reason + exit code. Single-replica by design.
        """
        _PLAIN = {
            "OOMKilled": "ran out of memory (OOMKilled)",
            "Error": "the app process exited with an error",
            "CrashLoopBackOff": "the app keeps crashing on start",
            "ContainerCannotRun": "the app command could not be run",
            "DeadlineExceeded": "the app took too long to start",
        }
        pod = await self._k8s.read_workspace_pod(namespace, slug)
        if pod is None:
            return {"health": "stopped", "ready": False, "restart_count": 0,
                    "crash_reason": None, "exit_code": None, "replicas": 1}
        status = getattr(pod, "status", None)
        cstatuses = getattr(status, "container_statuses", None) or []
        cs = next((c for c in cstatuses if getattr(c, "name", "") == "workspace"), None)
        if cs is None:
            return {"health": "starting", "ready": False, "restart_count": 0,
                    "crash_reason": None, "exit_code": None, "replicas": 1}
        ready = bool(getattr(cs, "ready", False))
        restart_count = int(getattr(cs, "restart_count", 0) or 0)
        waiting = getattr(getattr(cs, "state", None), "waiting", None)
        wreason = getattr(waiting, "reason", "") if waiting else ""
        last_term = getattr(getattr(cs, "last_state", None), "terminated", None)
        exit_code = getattr(last_term, "exit_code", None) if last_term else None
        term_reason = getattr(last_term, "reason", "") if last_term else ""
        crash_reason = None
        if wreason in ("CrashLoopBackOff", "Error") or term_reason in ("OOMKilled", "Error"):
            key = term_reason or wreason
            crash_reason = _PLAIN.get(key, key)
            if exit_code is not None:
                crash_reason = f"{crash_reason} (exit {exit_code})"
        # Degraded = crash-looping with repeated restarts; else ready→ok.
        if crash_reason and restart_count >= 3:
            health = "degraded"
        elif crash_reason:
            health = "crashed"
        elif ready:
            health = "ok"
        else:
            health = "starting"
        return {"health": health, "ready": ready, "restart_count": restart_count,
                "crash_reason": crash_reason, "exit_code": exit_code, "replicas": 1}

    def _provisioning_deadline_exceeded(self, workspace) -> bool:
        """True when the runtime has been provisioning longer than the
        configured deadline (0 disables the deadline)."""
        deadline = int(self._settings.provisioning_deadline_seconds or 0)
        if deadline <= 0:
            return False
        from datetime import datetime, timezone
        baseline = workspace.last_started_at or workspace.created_at
        if baseline is None:
            return False
        if baseline.tzinfo is None:
            baseline = baseline.replace(tzinfo=timezone.utc)
        elapsed = (datetime.now(timezone.utc) - baseline).total_seconds()
        return elapsed > deadline

    _PULL_FAILURE_REASONS = (
        "ImagePullBackOff", "ErrImagePull", "ErrImageNeverPull",
        "InvalidImageName",
    )
    _CONFIG_FAILURE_REASONS = (
        "CreateContainerConfigError", "CreateContainerError",
        "RunContainerError",
    )
    _EVENT_FAILURE_REASONS = (
        "FailedMount", "FailedAttachVolume", "FailedScheduling",
    )

    async def _diagnose_provisioning_stall(
        self, namespace: str, slug: str,
    ) -> Optional[str]:
        """Actionable one-line cause for a runtime stuck before ready, from
        container waiting reasons, pod conditions, and pod events. ``None``
        when provisioning looks healthy (normal pull / init / start)."""
        pod = await self._k8s.read_workspace_pod(namespace, slug)
        pod_phase = ""
        if pod is not None:
            status = getattr(pod, "status", None)
            pod_phase = getattr(status, "phase", "") or ""
            cstatuses = getattr(status, "container_statuses", None) or []
            istatuses = getattr(status, "init_container_statuses", None) or []
            for cs in list(cstatuses) + list(istatuses):
                waiting = getattr(getattr(cs, "state", None), "waiting", None)
                reason = getattr(waiting, "reason", "") if waiting else ""
                if reason in self._PULL_FAILURE_REASONS:
                    return (
                        f"Image pull failing ({reason}) — the runtime image "
                        "cannot be pulled from the registry"
                    )
                if reason in self._CONFIG_FAILURE_REASONS:
                    detail = getattr(waiting, "message", "") or reason
                    return f"Container cannot start ({reason}): {detail[:200]}"
            for cond in getattr(status, "conditions", None) or []:
                if (getattr(cond, "type", "") == "PodScheduled"
                        and str(getattr(cond, "status", "")) == "False"
                        and getattr(cond, "reason", "") == "Unschedulable"):
                    detail = getattr(cond, "message", "") or ""
                    return (
                        "Pod is unschedulable — waiting for cluster capacity"
                        + (f": {detail[:200]}" if detail else "")
                    )
        # Events catch what container statuses never show (volume attach/
        # mount failures, scheduling errors). Only consulted while the pod is
        # absent or still Pending — a Running pod with old FailedMount/
        # FailedScheduling events (routine transients during Recreate volume
        # handover) must not have them reported as the current cause.
        if pod is not None and pod_phase != "Pending":
            return None
        events = await self._k8s.read_workspace_pod_events(namespace, slug)
        for ev in reversed(events or []):
            if (ev.get("type") == "Warning"
                    and ev.get("reason") in self._EVENT_FAILURE_REASONS
                    and self._event_is_recent(ev)):
                return (
                    f"{ev.get('reason')}: {(ev.get('message') or '')[:200]}"
                )
        return None

    _EVENT_RECENCY_SECONDS = 600

    @classmethod
    def _event_is_recent(cls, event: dict) -> bool:
        """Events persist ~1h; only report ones fresh enough to plausibly be
        the current stall cause. Missing timestamp = assume recent."""
        ts = event.get("ts")
        if not ts:
            return True
        from datetime import datetime, timezone
        age = datetime.now(timezone.utc).timestamp() - float(ts)
        return age <= cls._EVENT_RECENCY_SECONDS

    async def _detect_pod_crash(
        self, namespace: str, slug: str,
    ) -> Optional[str]:
        """Return a short reason string if the workspace container is
        crash-looping, otherwise ``None``.

        We look at both the waiting reason (``CrashLoopBackOff`` /
        ``Error``) and the restart count so transient one-shot failures
        don't flip us to Error prematurely.
        """
        pod = await self._k8s.read_workspace_pod(namespace, slug)
        if pod is None:
            return None
        container_statuses = getattr(
            getattr(pod, "status", None), "container_statuses", None,
        ) or []
        for cs in container_statuses:
            if getattr(cs, "name", "") != "workspace":
                continue
            restart_count = int(getattr(cs, "restart_count", 0) or 0)
            state = getattr(cs, "state", None)
            waiting = getattr(state, "waiting", None) if state else None
            reason = getattr(waiting, "reason", "") if waiting else ""
            # CrashLoopBackOff after ≥2 restarts is a reliable "broken" signal.
            # A single startup crash still heals via k8s auto-restart, so we
            # tolerate it and only escalate on repeated failure.
            if reason == "CrashLoopBackOff" and restart_count >= 2:
                last_terminated = (
                    getattr(cs, "last_state", None).terminated
                    if getattr(cs, "last_state", None)
                    and getattr(getattr(cs, "last_state", None), "terminated", None)
                    else None
                )
                exit_code = getattr(last_terminated, "exit_code", None) if last_terminated else None
                term_reason = getattr(last_terminated, "reason", "") if last_terminated else ""
                detail = term_reason or "CrashLoopBackOff"
                if exit_code is not None:
                    detail = f"{detail} (exit {exit_code})"
                return f"{detail} after {restart_count} restarts"
        return None

    async def _derive_provision_phase(
        self, namespace: str, slug: str,
    ) -> Optional[str]:
        """Inspect the workspace pod and classify the current sub-phase.

        Returns one of:
          - ``scheduling``           — pod isn't yet placed on a node
          - ``pulling``              — provisioning the container (image pull)
          - ``installing_packages``  — install-packages init container
          - ``cloning_repo``         — clone-repo init container
          - ``starting``             — main container running but not ready
          - ``None``                 — can't classify; leave the stored phase alone
        """
        pod = await self._k8s.read_workspace_pod(namespace, slug)
        if pod is None:
            return "scheduling"

        status = getattr(pod, "status", None)
        if status is None:
            return "scheduling"

        phase = getattr(status, "phase", "") or ""

        # 1) Pod not yet scheduled → "scheduling".
        if phase == "Pending":
            conditions = getattr(status, "conditions", None) or []
            scheduled = any(
                getattr(c, "type", "") == "PodScheduled"
                and getattr(c, "status", "") == "True"
                for c in conditions
            )
            if not scheduled:
                return "scheduling"

        # 2) Init containers — surface which one is running.
        init_statuses = getattr(status, "init_container_statuses", None) or []
        for ics in init_statuses:
            name = getattr(ics, "name", "")
            state = getattr(ics, "state", None)
            if state is None:
                continue
            running = getattr(state, "running", None)
            waiting = getattr(state, "waiting", None)
            if running is not None:
                return _INIT_CONTAINER_TO_PHASE.get(name, "starting")
            # The first waiting-but-not-yet-terminated init container is
            # the "currently pending" one. Classify it the same way as if
            # it were running so the UI shows it now rather than later.
            if waiting is not None:
                terminated = getattr(state, "terminated", None)
                if terminated is None:
                    reason = getattr(waiting, "reason", "") or ""
                    if reason in ("PodInitializing", "ContainerCreating"):
                        return _INIT_CONTAINER_TO_PHASE.get(name, "pulling")

        # 3) Main container.
        container_statuses = getattr(status, "container_statuses", None) or []
        for cs in container_statuses:
            if getattr(cs, "name", "") != "workspace":
                continue
            state = getattr(cs, "state", None)
            if state is None:
                continue
            if getattr(state, "running", None) is not None:
                # Main container running but ready_replicas=0 on the
                # Deployment means the readiness probe hasn't flipped yet
                # (or there's no probe — currently we don't define one).
                return "starting"
            waiting = getattr(state, "waiting", None)
            if waiting is not None:
                reason = getattr(waiting, "reason", "") or ""
                if reason == "ContainerCreating":
                    return "pulling"
                if reason in ("ImagePullBackOff", "ErrImagePull"):
                    return "pulling"
                # PodInitializing while the workspace container waits for
                # init → the init branch above already classified; fall
                # through here means no init containers at all.
                return "pulling"

        # 4) Nothing classified yet — best guess during a brief window
        # between scheduling and the image pull starting.
        return "pulling"

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    async def _safe_cleanup_namespace(self, namespace: str) -> None:
        """Best-effort namespace delete for failed provisioning paths."""
        try:
            await self._k8s.delete_namespace(namespace)
        except Exception:
            logger.exception("Cleanup delete_namespace failed for %s", namespace)

    def get_open_url(self, workspace: Workspace) -> str:
        """Return the URL the UI should open in a new tab.

        For runtimes that support URL-based auth (Jupyter), we fetch the
        stored token, decrypt, and append it as a query parameter so the
        user never sees a login form. Other runtimes just get the bare
        ingress URL (their entrypoints fall through to ``--auth=none``).
        """
        base = (
            workspace.workspace_url
            or (f"https://{workspace.ingress_host}" if workspace.ingress_host else "")
        )
        if not base:
            return ""
        runtime_slug = workspace.runtime_slug or ""
        if runtime_slug not in _RUNTIMES_SUPPORTING_URL_TOKEN:
            return base
        try:
            token_enc = self._read_access_token_enc(workspace.id)
            token = _decrypt_token(token_enc, self._settings.token_encryption_key)
        except Exception as e:
            logger.warning("get_open_url: token decode failed for %s: %s",
                           workspace.slug, e)
            return base
        return build_open_url(
            base_url=base, runtime_slug=runtime_slug, token=token,
        )

    def _read_access_token_enc(self, workspace_id: UUID) -> str:
        """Raw accessor for the encrypted access token column."""
        with self._repo._get_cursor() as cursor:  # intentional: internal to package
            cursor.execute(
                "SELECT access_token_enc FROM compute_workspaces WHERE id = %s",
                (str(workspace_id),),
            )
            row = cursor.fetchone()
            if row is None or row["access_token_enc"] is None:
                raise ValueError("No stored access token")
            return str(row["access_token_enc"])


# Silence unused imports kept for downstream modules.
_ = asyncio, os

__all__ = [
    "ResolvedWorkspaceConfig",
    "WorkspaceProvisioner",
]

"""Async Kubernetes client wrapper for the Compute module.

Thin typed wrapper around ``kubernetes_asyncio`` used by the provisioner and
admin routes. Keeps all k8s-facing operations here so the rest of the module
(repository, routes, UI) stays ignorant of CRD details.

Design choices:

* **One async client loaded per-process**, initialized lazily.
* **Every operation is idempotent-friendly**: delete-if-exists swallows 404s,
  create methods use ``apply`` semantics where it matters (ConfigMaps).
* **No hidden retries** — provisioner decides policy.
* **Dry-run mode** (``COMPUTE_DRY_RUN=1``): client still constructs manifests
  (so we can assert on them in tests) but never calls the API.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Optional

from kubernetes_asyncio import client as k8s
from kubernetes_asyncio import config as k8s_config
from kubernetes_asyncio.client.exceptions import ApiException
from kubernetes_asyncio.stream import WsApiClient


# k8s pod-exec channel numbers (prefix byte on each WS message).
# See https://kubernetes.io/docs/reference/using-api/ (pod exec subresource).
EXEC_STDIN_CHANNEL = 0
EXEC_STDOUT_CHANNEL = 1
EXEC_STDERR_CHANNEL = 2
EXEC_ERROR_CHANNEL = 3
EXEC_RESIZE_CHANNEL = 4

# Largest slice of a single un-terminated log line the follow stream will hold
# before flushing it to the caller as its own line (spec 18a40ef3).
LOG_LINE_FLUSH_BYTES = 64 * 1024

from core.compute import names
from core.compute.config import ComputeSettings, get_compute_settings

# How long ensure_namespace waits for a same-name Terminating namespace to
# finish deleting before giving up with a clear error.
_TERMINATING_WAIT_SECONDS = 20.0

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Data containers
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ContainerResources:
    cpus: float
    memory_mb: int


def build_env_sources(spec: "WorkspacePodSpec") -> "tuple[list, list]":
    """Render (env, env_from) for a workspace container.

    ``env`` is the explicit system-injected vars (``spec.env_vars``); k8s
    evaluates these at higher precedence than ``env_from``, so system vars
    win structurally even if a reserved key slipped past validation.
    ``env_from`` layers ConfigMap (plain admin) then Secret (secret admin).
    """
    env = [k8s.V1EnvVar(name=k, value=v) for k, v in spec.env_vars.items()]
    env_from: list = []
    for cm_name in spec.env_from_configmaps:
        env_from.append(
            k8s.V1EnvFromSource(config_map_ref=k8s.V1ConfigMapEnvSource(name=cm_name))
        )
    for secret_name in spec.env_from_secrets:
        env_from.append(
            k8s.V1EnvFromSource(secret_ref=k8s.V1SecretEnvSource(name=secret_name))
        )
    return env, env_from


@dataclass(frozen=True)
class InitContainerSpec:
    name: str
    image: str
    command: list[str]
    volume_mounts: list[tuple[str, str]]  # (volume_name, mount_path)


@dataclass(frozen=True)
class WorkspacePodSpec:
    """Inputs needed to render the workspace Pod/Deployment."""

    slug: str
    runtime_image: str
    runtime_app_port: int
    resources: ContainerResources
    env_vars: dict[str, str]
    init_containers: list[InitContainerSpec]
    extra_volumes: list[tuple[str, dict[str, Any]]]  # (volume_name, volume_spec_dict)
    # Per-instance admin env-var sources mounted via envFrom (WS 2e20b90c).
    # Layering base->top: ConfigMap (plain) -> Secret (secret) -> explicit
    # ``env`` (system, from ``env_vars``). Kubernetes evaluates explicit env at
    # higher precedence than envFrom, so system vars win STRUCTURALLY.
    env_from_configmaps: list[str] = field(default_factory=list)
    env_from_secrets: list[str] = field(default_factory=list)
    # Application-type overrides (v1.3). When set, the pod runs ``app_command``
    # instead of the image entrypoint, and the Ingress serves ``ingress_host``
    # (the app subdomain) with ``tls_secret_name`` + ``ingress_middlewares``
    # (the access-tier forward-auth). ``app_health_path`` adds an HTTP liveness
    # probe. All None for development Runtimes (image default + compute host).
    app_command: Optional[str] = None
    app_health_path: Optional[str] = None
    ingress_host: Optional[str] = None
    tls_secret_name: Optional[str] = None
    ingress_middlewares: Optional[str] = None
    # Headless Agents (v1.4 D12) skip the Ingress entirely — reachable only via
    # the internal ClusterIP Service by the invocation choke point.
    create_ingress: bool = True
    # When set, the READINESS probe becomes an HTTP GET on this path instead
    # of the TCP default. Model pods (spec fb278c86) gate on /v2/health/ready
    # so 'pod Ready' means 'model loaded and serving', which lets the surge
    # promote trust compute's ready status with no direct health poll.
    readiness_http_path: Optional[str] = None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def parse_k8s_quantity(q: Any) -> float:
    """Parse k8s resource quantity to a float.

    CPU returned in cores; memory in MiB. Based on CribPOC's ``parse_k8s_quantity``.
    """
    if q is None:
        return 0.0
    s = str(q)
    try:
        if s.endswith("n"):
            return float(s[:-1]) / 1e9
        if s.endswith("u"):
            return float(s[:-1]) / 1e6
        if s.endswith("m"):
            return float(s[:-1]) / 1000.0
        if s.endswith("Ki"):
            return float(s[:-2]) / 1024.0
        if s.endswith("Mi"):
            return float(s[:-2])
        if s.endswith("Gi"):
            return float(s[:-2]) * 1024.0
        return float(s)
    except (TypeError, ValueError):
        return 0.0


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------


class K8sClient:
    """Async Kubernetes client facade for workspace provisioning."""

    def __init__(self, settings: Optional[ComputeSettings] = None) -> None:
        self._settings = settings or get_compute_settings()
        self._loaded = False
        self._api_client: Optional[k8s.ApiClient] = None

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def load(self) -> None:
        """Load kube config (in-cluster first, fall back to local kubeconfig)."""
        if self._loaded:
            return
        if self._settings.dry_run:
            self._loaded = True
            return
        try:
            k8s_config.load_incluster_config()
        except k8s_config.ConfigException:
            try:
                await k8s_config.load_kube_config()
            except Exception as e:
                raise RuntimeError(
                    "Could not load Kubernetes config (neither in-cluster nor "
                    f"local kubeconfig available): {e}"
                ) from e
        self._api_client = k8s.ApiClient()
        self._loaded = True

    async def close(self) -> None:
        if self._api_client is not None:
            await self._api_client.close()
            self._api_client = None
        self._loaded = False

    async def __aenter__(self) -> "K8sClient":
        await self.load()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.close()

    @property
    def settings(self) -> ComputeSettings:
        return self._settings

    # ------------------------------------------------------------------
    # API accessors
    # ------------------------------------------------------------------

    def _core(self) -> k8s.CoreV1Api:
        return k8s.CoreV1Api(self._api_client)

    def _apps(self) -> k8s.AppsV1Api:
        return k8s.AppsV1Api(self._api_client)

    def _net(self) -> k8s.NetworkingV1Api:
        return k8s.NetworkingV1Api(self._api_client)

    def _batch(self) -> k8s.BatchV1Api:
        return k8s.BatchV1Api(self._api_client)

    def _custom(self) -> k8s.CustomObjectsApi:
        return k8s.CustomObjectsApi(self._api_client)

    # ------------------------------------------------------------------
    # Namespaces
    # ------------------------------------------------------------------

    async def ensure_namespace(self, namespace: str, labels: dict[str, str] | None = None) -> None:
        """Create a namespace if it doesn't exist.

        A same-name namespace in ``Terminating`` (delete → recreate race, or
        the orphan reaper) is NOT usable: every object create inside it fails
        with a NamespaceTerminating 403. Wait briefly for the deletion to
        finish, then create fresh; raise a clear error if it doesn't clear.
        """
        if self._settings.dry_run:
            logger.info("[dry-run] ensure_namespace(%s)", namespace)
            return
        await self.load()
        body = k8s.V1Namespace(
            metadata=k8s.V1ObjectMeta(name=namespace, labels=labels or {}),
        )
        try:
            await self._core().create_namespace(body=body)
            return
        except ApiException as e:
            if e.status != 409:  # already exists
                raise
        try:
            existing = await self._core().read_namespace(name=namespace)
            phase = getattr(getattr(existing, "status", None), "phase", "")
        except ApiException:
            phase = ""
        if phase != "Terminating":
            return  # exists and usable
        deadline = asyncio.get_event_loop().time() + _TERMINATING_WAIT_SECONDS
        while asyncio.get_event_loop().time() < deadline:
            await asyncio.sleep(1)
            try:
                await self._core().read_namespace(name=namespace)
            except ApiException as e:
                if e.status == 404:  # deletion finished — create fresh
                    await self._core().create_namespace(body=body)
                    return
                raise
        raise RuntimeError(
            f"namespace {namespace} is still terminating from a previous "
            "instance — wait a moment and retry"
        )

    async def apply_resource_quota(
        self, namespace: str, *, cpu: str, memory: str, pods: int,
        storage: str, labels: dict[str, str] | None = None,
    ) -> None:
        """Create/replace the namespace ResourceQuota (= Workspace quota).

        Over-quota provisioning is then rejected by the API server with a
        clear 403, which the provisioner surfaces to the caller.
        """
        if self._settings.dry_run:
            logger.info("[dry-run] apply_resource_quota(%s)", namespace)
            return
        await self.load()
        body = k8s.V1ResourceQuota(
            metadata=k8s.V1ObjectMeta(name="workspace-quota", labels=labels or {}),
            spec=k8s.V1ResourceQuotaSpec(hard={
                "requests.cpu": cpu,
                "limits.cpu": cpu,
                "requests.memory": memory,
                "limits.memory": memory,
                "pods": str(pods),
                "requests.storage": storage,
                "persistentvolumeclaims": str(pods * 2),
            }),
        )
        try:
            await self._core().create_namespaced_resource_quota(namespace, body)
        except ApiException as e:
            if e.status == 409:
                await self._core().replace_namespaced_resource_quota(
                    "workspace-quota", namespace, body)
            else:
                raise

    async def apply_limit_range(
        self, namespace: str, *, default_cpu: str, default_memory: str,
        labels: dict[str, str] | None = None,
    ) -> None:
        """Default container requests/limits so unspecified pods still count
        against the quota."""
        if self._settings.dry_run:
            logger.info("[dry-run] apply_limit_range(%s)", namespace)
            return
        await self.load()
        body = k8s.V1LimitRange(
            metadata=k8s.V1ObjectMeta(name="workspace-limits", labels=labels or {}),
            spec=k8s.V1LimitRangeSpec(limits=[k8s.V1LimitRangeItem(
                type="Container",
                default={"cpu": default_cpu, "memory": default_memory},
                default_request={"cpu": default_cpu, "memory": default_memory},
            )]),
        )
        try:
            await self._core().create_namespaced_limit_range(namespace, body)
        except ApiException as e:
            if e.status == 409:
                await self._core().replace_namespaced_limit_range(
                    "workspace-limits", namespace, body)
            else:
                raise

    async def apply_network_policy(
        self, namespace: str, *, ingress_namespace: str = "kube-system",
        labels: dict[str, str] | None = None, allow_ssh: bool = False,
    ) -> None:
        """Namespace-boundary isolation: deny cross-WORKSPACE ingress while
        allowing (a) intra-namespace traffic and (b) the ingress controller
        + LoadBalancer (Traefik/klipper in kube-system), so the in-container
        UI is reachable via its per-workspace Ingress. Without the
        kube-system allow, Connect 502s (WS bug 6a2e1373) because k3s
        (kube-router) DOES enforce NetworkPolicy."""
        if self._settings.dry_run:
            logger.info("[dry-run] apply_network_policy(%s)", namespace)
            return
        await self.load()
        ingress_rules = [k8s.V1NetworkPolicyIngressRule(
            _from=[
                # same workspace namespace
                k8s.V1NetworkPolicyPeer(
                    namespace_selector=k8s.V1LabelSelector(
                        match_labels={"kubernetes.io/metadata.name": namespace}),
                ),
                # ingress controller + SSH LoadBalancer (kube-system)
                k8s.V1NetworkPolicyPeer(
                    namespace_selector=k8s.V1LabelSelector(
                        match_labels={"kubernetes.io/metadata.name": ingress_namespace}),
                ),
                # the platform namespace — the Agent invocation choke
                # point (compute) reaches headless agents here (v1.4 D14).
                k8s.V1NetworkPolicyPeer(
                    namespace_selector=k8s.V1LabelSelector(
                        match_labels={"kubernetes.io/metadata.name":
                                      self._settings.system_namespace}),
                ),
            ],
        )]
        if allow_ssh:
            # Development runtimes: sshd on port 22 must be reachable from
            # outside the cluster via the NodePort Service. NodePort traffic
            # arrives with a non-namespace source (LAN client / SNAT'd node
            # IP), which none of the namespace selectors above match — so
            # open port 22 to all sources. Auth is sshd's job (pubkey-only,
            # no root, no passwords); every other port stays isolated.
            ingress_rules.append(k8s.V1NetworkPolicyIngressRule(
                ports=[k8s.V1NetworkPolicyPort(port=22, protocol="TCP")],
            ))
        body = k8s.V1NetworkPolicy(
            metadata=k8s.V1ObjectMeta(name="workspace-isolation", labels=labels or {}),
            spec=k8s.V1NetworkPolicySpec(
                pod_selector=k8s.V1LabelSelector(),
                policy_types=["Ingress"],
                ingress=ingress_rules,
            ),
        )
        try:
            await self._net().create_namespaced_network_policy(namespace, body)
        except ApiException as e:
            if e.status == 409:
                await self._net().replace_namespaced_network_policy(
                    "workspace-isolation", namespace, body)
            else:
                raise

    async def apply_model_network_policy(
        self,
        namespace: str,
        labels: dict[str, str] | None = None,
    ) -> None:
        """Seal a Model Deployment namespace (spec fb278c86 D10): ingress is
        admitted ONLY from the serving router (which owns all auth) plus
        Prometheus (metrics scrape). Replaces the standard workspace-isolation
        policy — same object name so exactly one policy governs the namespace.
        kubelet probes originate from the node, not a pod, so they are
        unaffected on kube-router."""
        if self._settings.dry_run:
            logger.info("[dry-run] apply_model_network_policy(%s)", namespace)
            return
        await self.load()
        system_ns_peer = k8s.V1LabelSelector(
            match_labels={"kubernetes.io/metadata.name": self._settings.system_namespace})
        body = k8s.V1NetworkPolicy(
            metadata=k8s.V1ObjectMeta(name="workspace-isolation", labels=labels or {}),
            spec=k8s.V1NetworkPolicySpec(
                pod_selector=k8s.V1LabelSelector(),
                policy_types=["Ingress"],
                ingress=[k8s.V1NetworkPolicyIngressRule(
                    _from=[
                        # the serving router (data plane, owns ALL auth)
                        k8s.V1NetworkPolicyPeer(
                            namespace_selector=system_ns_peer,
                            pod_selector=k8s.V1LabelSelector(
                                match_labels={"app.kubernetes.io/name":
                                              "catalyst-serving-router"}),
                        ),
                        # Prometheus scrapes MLServer metrics (phase 2)
                        k8s.V1NetworkPolicyPeer(
                            namespace_selector=system_ns_peer,
                            pod_selector=k8s.V1LabelSelector(
                                match_labels={"app.kubernetes.io/name": "prometheus"}),
                        ),
                    ],
                )],
            ),
        )
        try:
            await self._net().create_namespaced_network_policy(namespace, body)
        except ApiException as e:
            if e.status == 409:
                await self._net().replace_namespaced_network_policy(
                    "workspace-isolation", namespace, body)
            else:
                raise

    async def delete_namespace(self, namespace: str) -> None:
        """Delete a namespace (cascades to all child objects)."""
        if self._settings.dry_run:
            logger.info("[dry-run] delete_namespace(%s)", namespace)
            return
        await self.load()
        try:
            await self._core().delete_namespace(name=namespace)
        except ApiException as e:
            if e.status != 404:
                raise

    async def namespace_exists(self, namespace: str) -> bool:
        if self._settings.dry_run:
            return True
        await self.load()
        try:
            await self._core().read_namespace(name=namespace)
            return True
        except ApiException as e:
            if e.status == 404:
                return False
            raise

    # ------------------------------------------------------------------
    # PVCs
    # ------------------------------------------------------------------

    async def create_pvc(
        self,
        namespace: str,
        name: str,
        storage_gb: int,
        *,
        labels: dict[str, str] | None = None,
        annotations: dict[str, str] | None = None,
    ) -> None:
        if self._settings.dry_run:
            logger.info("[dry-run] create_pvc(%s/%s, %dGi)", namespace, name, storage_gb)
            return
        await self.load()
        pvc = k8s.V1PersistentVolumeClaim(
            metadata=k8s.V1ObjectMeta(
                name=name,
                namespace=namespace,
                labels=labels or {},
                annotations=annotations or {},
            ),
            spec=k8s.V1PersistentVolumeClaimSpec(
                access_modes=["ReadWriteOnce"],
                resources=k8s.V1VolumeResourceRequirements(
                    requests={"storage": f"{storage_gb}Gi"}
                ),
                storage_class_name=self._settings.storage_class,
            ),
        )
        try:
            await self._core().create_namespaced_persistent_volume_claim(
                namespace=namespace, body=pvc
            )
        except ApiException as e:
            if e.status != 409:
                raise

    async def pvc_exists(self, namespace: str, name: str) -> bool:
        """True when the claim exists and is not being deleted."""
        if self._settings.dry_run:
            return True
        await self.load()
        try:
            pvc = await self._core().read_namespaced_persistent_volume_claim(name=name, namespace=namespace)
        except ApiException as e:
            if e.status == 404:
                return False
            raise
        return getattr(getattr(pvc, "metadata", None), "deletion_timestamp", None) is None

    async def delete_pvc(self, namespace: str, name: str) -> None:
        if self._settings.dry_run:
            return
        await self.load()
        try:
            await self._core().delete_namespaced_persistent_volume_claim(
                name=name, namespace=namespace
            )
        except ApiException as e:
            if e.status != 404:
                raise

    # ------------------------------------------------------------------
    # Volume inspector (ephemeral pod on a retained PVC — WS 3477a6f7 P2)
    # ------------------------------------------------------------------

    async def create_inspector_pod(
        self, namespace: str, slug: str, pvc_name: str, image: str,
        *, ttl_seconds: int = 3600,
    ) -> None:
        """Create an ephemeral inspector pod that mounts an existing (retained)
        PVC at ``/home/workspace`` so a user can browse/recover/commit its files
        through a terminal. Bare pod, ``restartPolicy: Never`` with an
        ``activeDeadlineSeconds`` TTL (auto-teardown). Labelled with the
        workspace slug so the existing pod-exec selector finds it. Idempotent
        (a 409 = already inspecting is tolerated)."""
        if self._settings.dry_run:
            logger.info("[dry-run] create_inspector_pod(%s/%s)", namespace, slug)
            return
        await self.load()
        labels = {
            **names.workspace_selector_labels(slug),
            "catalyst.io/inspector": "true",
            "app.kubernetes.io/managed-by": "catalyst-compute",
        }
        pod = k8s.V1Pod(
            metadata=k8s.V1ObjectMeta(
                name=f"inspect-{slug}", namespace=namespace, labels=labels),
            spec=k8s.V1PodSpec(
                restart_policy="Never",
                active_deadline_seconds=ttl_seconds,
                image_pull_secrets=[
                    k8s.V1LocalObjectReference(name=self._settings.registry_pull_secret)],
                security_context=k8s.V1PodSecurityContext(
                    fs_group=1000, fs_group_change_policy="OnRootMismatch"),
                containers=[k8s.V1Container(
                    name="workspace",
                    image=image,
                    command=["/bin/sh", "-c", "sleep infinity"],
                    volume_mounts=[k8s.V1VolumeMount(
                        name="workspace-data", mount_path="/home/workspace")],
                )],
                volumes=[k8s.V1Volume(
                    name="workspace-data",
                    persistent_volume_claim=k8s.V1PersistentVolumeClaimVolumeSource(
                        claim_name=pvc_name))],
            ),
        )
        try:
            await self._core().create_namespaced_pod(namespace=namespace, body=pod)
        except ApiException as e:
            if e.status != 409:
                raise

    async def delete_inspector_pod(self, namespace: str, slug: str) -> None:
        """Delete the inspector pod (idempotent). The PVC is left untouched."""
        if self._settings.dry_run:
            return
        await self.load()
        try:
            await self._core().delete_namespaced_pod(
                name=f"inspect-{slug}", namespace=namespace)
        except ApiException as e:
            if e.status != 404:
                raise

    async def get_inspector_pod_phase(
        self, namespace: str, slug: str,
    ) -> Optional[str]:
        """Return the inspector pod's phase (Pending/Running/…) or None if it
        does not exist."""
        if self._settings.dry_run:
            return None
        await self.load()
        try:
            pod = await self._core().read_namespaced_pod(
                name=f"inspect-{slug}", namespace=namespace)
        except ApiException as e:
            if e.status == 404:
                return None
            raise
        return pod.status.phase if pod and pod.status else None

    # ------------------------------------------------------------------
    # ConfigMaps
    # ------------------------------------------------------------------

    async def apply_configmap(
        self,
        namespace: str,
        name: str,
        data: dict[str, str],
        *,
        labels: dict[str, str] | None = None,
    ) -> None:
        """Create or replace a ConfigMap."""
        if self._settings.dry_run:
            return
        await self.load()
        cm = k8s.V1ConfigMap(
            metadata=k8s.V1ObjectMeta(name=name, namespace=namespace, labels=labels or {}),
            data=data,
        )
        try:
            await self._core().create_namespaced_config_map(namespace=namespace, body=cm)
        except ApiException as e:
            if e.status == 409:
                await self._core().replace_namespaced_config_map(
                    name=name, namespace=namespace, body=cm
                )
            else:
                raise

    async def delete_configmap(self, namespace: str, name: str) -> None:
        if self._settings.dry_run:
            return
        await self.load()
        try:
            await self._core().delete_namespaced_config_map(name=name, namespace=namespace)
        except ApiException as e:
            if e.status != 404:
                raise

    # ------------------------------------------------------------------
    # Secrets
    # ------------------------------------------------------------------

    async def apply_secret(
        self,
        namespace: str,
        name: str,
        string_data: dict[str, str],
        *,
        labels: dict[str, str] | None = None,
    ) -> None:
        if self._settings.dry_run:
            return
        await self.load()
        secret = k8s.V1Secret(
            metadata=k8s.V1ObjectMeta(name=name, namespace=namespace, labels=labels or {}),
            string_data=string_data,
            type="Opaque",
        )
        try:
            await self._core().create_namespaced_secret(namespace=namespace, body=secret)
        except ApiException as e:
            if e.status == 409:
                await self._core().replace_namespaced_secret(
                    name=name, namespace=namespace, body=secret
                )
            else:
                raise

    async def delete_secret(self, namespace: str, name: str) -> None:
        """Delete a Secret (best-effort; 404 is ignored)."""
        if self._settings.dry_run:
            return
        await self.load()
        try:
            await self._core().delete_namespaced_secret(name=name, namespace=namespace)
        except ApiException as e:
            if e.status != 404:
                raise

    async def read_secret_data(self, namespace: str, name: str) -> dict[str, str]:
        """Base64-decoded ``data`` of a Secret; ``{}`` if it doesn't exist."""
        if self._settings.dry_run:
            return {}
        await self.load()
        try:
            sec = await self._core().read_namespaced_secret(
                name=name, namespace=namespace,
            )
        except ApiException as e:
            if e.status == 404:
                return {}
            raise
        return {
            k: base64.b64decode(v).decode("utf-8", "replace")
            for k, v in (sec.data or {}).items()
        }

    async def copy_secret(
        self,
        *,
        source_namespace: str,
        source_name: str,
        target_namespace: str,
        target_name: Optional[str] = None,
    ) -> None:
        """Copy a Secret across namespaces (used for the wildcard TLS cert).

        Per-workspace Ingress objects need the TLS cert in their own namespace.
        This is a straight read-and-write; we preserve ``data`` and ``type``
        but strip any namespace-specific metadata that would be rejected on
        re-apply.
        """
        if self._settings.dry_run:
            return
        await self.load()
        target_name = target_name or source_name
        try:
            src = await self._core().read_namespaced_secret(
                name=source_name, namespace=source_namespace,
            )
        except ApiException as e:
            if e.status == 404:
                raise RuntimeError(
                    f"Source secret {source_namespace}/{source_name} not found"
                ) from e
            raise

        body = k8s.V1Secret(
            metadata=k8s.V1ObjectMeta(
                name=target_name,
                namespace=target_namespace,
                labels={
                    "app.kubernetes.io/managed-by": "catalyst-compute",
                    "catalyst.io/tls-source": source_namespace,
                },
            ),
            type=src.type,
            data=src.data,
        )
        try:
            await self._core().create_namespaced_secret(
                namespace=target_namespace, body=body,
            )
        except ApiException as e:
            if e.status == 409:
                await self._core().replace_namespaced_secret(
                    name=target_name, namespace=target_namespace, body=body,
                )
            else:
                raise

    async def list_tls_copies(self, source_namespace: str) -> list[Any]:
        """Every certificate ``copy_secret`` made from ``source_namespace``."""
        if self._settings.dry_run:
            return []
        await self.load()
        found = await self._core().list_secret_for_all_namespaces(
            label_selector=f"catalyst.io/tls-source={source_namespace}",
            field_selector="type=kubernetes.io/tls",
        )
        return found.items

    async def read_tls_secret(self, namespace: str, name: str) -> dict[str, str]:
        """The data of a certificate Secret, still base64 encoded. Raises
        ``ValueError`` while it holds no certificate or no key."""
        await self.load()
        data = (await self._core().read_namespaced_secret(name=name, namespace=namespace)).data or {}
        if not data.get("tls.crt") or not data.get("tls.key"):
            raise ValueError(f"{namespace}/{name} holds no certificate")
        return data

    async def replace_tls_copy(self, copy: Any, data: dict[str, str]) -> bool:
        """Give a listed copy new data. False when it was deleted or changed
        since it was listed (a delete or a start won); never creates it."""
        copy.data = data
        try:
            await self._core().replace_namespaced_secret(
                name=copy.metadata.name, namespace=copy.metadata.namespace, body=copy,
            )
        except ApiException as e:
            if e.status in (404, 409):
                return False
            raise
        return True

    # ------------------------------------------------------------------
    # Workspace workload
    # ------------------------------------------------------------------

    async def create_workspace_workload(
        self,
        namespace: str,
        spec: WorkspacePodSpec,
        *,
        labels: dict[str, str] | None = None,
        annotations: dict[str, str] | None = None,
        pvc_name: "str | None",
        create_ssh_service: bool = True,
        ssh_nodeport: "int | None" = None,
    ) -> None:
        """Create the Deployment + ClusterIP + SSH NodePort Service + Ingress.

        ``pvc_name=None`` mounts an ephemeral emptyDir as workspace-data
        instead of a PVC (model pods — the artifact is pulled at startup, so
        nothing needs to survive a restart).

        ``create_ssh_service=False`` skips the SSH NodePort Service (app /
        model / agent runtimes have no usable sshd). ``ssh_nodeport`` pins the
        node port on resume so a workspace keeps its SSH endpoint across
        hibernate cycles; if the pinned port is taken we fall back to
        auto-allocation (the READY poll re-reads and persists the real port).

        Mirrors CribPOC's ``create_workspace`` but without the inline PVC/CM
        steps (those are handled separately by the provisioner so we can
        retry each step independently).
        """
        app_name = names.workspace_app_name(spec.slug)
        # Pod template + object metadata carry the FULL identity label set
        # (runtime-id/type/workspace/project) for metrics attribution; the
        # Deployment selector stays minimal + stable (it is immutable once
        # created). k8s requires the selector to be a subset of template labels.
        pod_labels = labels or names.workspace_labels(spec.slug)
        selector_labels = names.workspace_selector_labels(spec.slug)

        # ---- Container ----
        env, env_from = build_env_sources(spec)
        container = k8s.V1Container(
            name="workspace",
            image=spec.runtime_image,
            # Application process model (D5): an explicit app_command (from
            # foundry.yaml or the panel) overrides the image entrypoint. Third-
            # party apps leave it None and run the image default.
            command=(["sh", "-c", spec.app_command] if spec.app_command else None),
            # Always re-pull so a Kaniko rebuild pushing a new image
            # under the same tag (e.g. ``:v2``) actually reaches the node.
            # Without this, containerd keeps the stale digest pinned for
            # any non-``:latest`` tag and restarted pods use the old image.
            image_pull_policy="Always",
            ports=[
                k8s.V1ContainerPort(container_port=spec.runtime_app_port, name="http"),
                k8s.V1ContainerPort(container_port=22, name="ssh"),
            ],
            resources=k8s.V1ResourceRequirements(
                requests={
                    "cpu": str(spec.resources.cpus),
                    "memory": f"{spec.resources.memory_mb}Mi",
                },
                limits={
                    "cpu": str(spec.resources.cpus),
                    "memory": f"{spec.resources.memory_mb}Mi",
                },
            ),
            env=env or None,
            env_from=env_from or None,
            volume_mounts=[
                k8s.V1VolumeMount(name="workspace-data", mount_path="/home/workspace")
            ],
            # Readiness gated on the app actually listening on its port, so
            # the workspace only reports ``ready`` once the in-container UI
            # (JupyterLab/code-server/etc.) is serving — otherwise Connect
            # races ahead of the app and hits a 502 (WS bug 6a2e1373).
            # startupProbe gives slow runtimes headroom (packages install +
            # repo clone happen in init containers, but the app itself can
            # still take a while to bind).
            startup_probe=k8s.V1Probe(
                tcp_socket=k8s.V1TCPSocketAction(port=spec.runtime_app_port),
                period_seconds=3,
                # Run-from-repo apps (app_command set) bootstrap dependencies
                # in-process on first boot (foundry-app-run: venv + pip /
                # npm install), so they get ~5 min vs the usual ~3.
                failure_threshold=(100 if spec.app_command else 60),
            ),
            readiness_probe=(
                k8s.V1Probe(
                    http_get=k8s.V1HTTPGetAction(
                        path=spec.readiness_http_path, port=spec.runtime_app_port),
                    period_seconds=5,
                    failure_threshold=3,
                ) if spec.readiness_http_path else k8s.V1Probe(
                    tcp_socket=k8s.V1TCPSocketAction(port=spec.runtime_app_port),
                    period_seconds=5,
                    failure_threshold=3,
                )
            ),
            # App liveness (D10): HTTP GET on the declared health_path restarts
            # a hung app. TCP-only for third-party apps without a health path.
            liveness_probe=(
                k8s.V1Probe(
                    http_get=k8s.V1HTTPGetAction(
                        path=spec.app_health_path, port=spec.runtime_app_port),
                    initial_delay_seconds=30, period_seconds=15, failure_threshold=4,
                ) if spec.app_health_path else None
            ),
        )

        # ---- Volumes ----
        volumes = [
            k8s.V1Volume(
                name="workspace-data",
                persistent_volume_claim=k8s.V1PersistentVolumeClaimVolumeSource(
                    claim_name=pvc_name,
                ),
            ) if pvc_name else k8s.V1Volume(
                name="workspace-data",
                empty_dir=k8s.V1EmptyDirVolumeSource(),
            )
        ]
        for vol_name, vol_spec in spec.extra_volumes:
            # vol_spec is a dict that we'll rehydrate into the right volume source.
            if "config_map" in vol_spec:
                volumes.append(
                    k8s.V1Volume(
                        name=vol_name,
                        config_map=k8s.V1ConfigMapVolumeSource(**vol_spec["config_map"]),
                    )
                )
            elif "secret" in vol_spec:
                volumes.append(
                    k8s.V1Volume(
                        name=vol_name,
                        secret=k8s.V1SecretVolumeSource(**vol_spec["secret"]),
                    )
                )
            elif "empty_dir" in vol_spec:
                volumes.append(k8s.V1Volume(name=vol_name, empty_dir=k8s.V1EmptyDirVolumeSource()))

        # ---- Init containers ----
        init_containers: list[k8s.V1Container] = []
        for ic in spec.init_containers:
            mounts = [
                k8s.V1VolumeMount(name=v, mount_path=p) for v, p in ic.volume_mounts
            ]
            init_containers.append(
                k8s.V1Container(
                    name=ic.name,
                    image=ic.image,
                    command=ic.command,
                    volume_mounts=mounts,
                )
            )

        # ---- Deployment ----
        deployment = k8s.V1Deployment(
            metadata=k8s.V1ObjectMeta(
                name=app_name,
                namespace=namespace,
                labels=pod_labels,
                annotations=annotations or {},
            ),
            spec=k8s.V1DeploymentSpec(
                replicas=1,
                # The workload mounts a Longhorn RWO PVC: the default
                # RollingUpdate strategy surges a second pod that can never
                # mount the volume the old pod holds, wedging every rollout
                # (resume, image change) forever. Recreate kills the old pod
                # before starting the new one so the volume is free.
                strategy=k8s.V1DeploymentStrategy(type="Recreate"),
                selector=k8s.V1LabelSelector(match_labels=selector_labels),
                template=k8s.V1PodTemplateSpec(
                    metadata=k8s.V1ObjectMeta(labels=pod_labels),
                    spec=k8s.V1PodSpec(
                        containers=[container],
                        init_containers=init_containers or None,
                        volumes=volumes,
                        # Pull runtime images from the private Forgejo OCI
                        # registry (secret copied into this namespace at
                        # provision).
                        image_pull_secrets=[
                            k8s.V1LocalObjectReference(name=self._settings.registry_pull_secret)
                        ],
                        # Workspace runtime images run as uid 1000. Setting
                        # fsGroup ensures the mounted PVC is group-writable
                        # by that user; without this, Jupyter/etc. can't
                        # write ``.local``/``.jupyter`` on first start.
                        security_context=k8s.V1PodSecurityContext(
                            fs_group=1000,
                            fs_group_change_policy="OnRootMismatch",
                        ),
                    ),
                ),
            ),
        )

        # ---- Services ----
        # Service selectors use the stable minimal label set (same as the
        # Deployment selector) so they keep matching pods regardless of the
        # extra identity labels; metadata labels carry the full set.
        http_service = k8s.V1Service(
            metadata=k8s.V1ObjectMeta(
                name=app_name, namespace=namespace, labels=pod_labels
            ),
            spec=k8s.V1ServiceSpec(
                selector=selector_labels,
                ports=[
                    k8s.V1ServicePort(
                        port=80, target_port=spec.runtime_app_port, protocol="TCP",
                        name="http",
                    )
                ],
            ),
        )
        ssh_service = k8s.V1Service(
            metadata=k8s.V1ObjectMeta(
                name=names.workspace_ssh_service_name(spec.slug),
                namespace=namespace,
                labels=pod_labels,
            ),
            spec=k8s.V1ServiceSpec(
                type="NodePort",
                selector=selector_labels,
                ports=[k8s.V1ServicePort(
                    port=22, target_port=22, protocol="TCP", name="ssh",
                    node_port=ssh_nodeport,
                )],
            ),
        )

        # ---- Ingress ----
        # Apps (v1.3) serve at their subdomain (spec.ingress_host) with the
        # wildcard app cert + the access-tier middleware; development Runtimes
        # keep the compute host + embed-headers middleware.
        host = spec.ingress_host or names.workspace_ingress_host(
            spec.slug, self._settings.ingress_domain)
        tls_secret = spec.tls_secret_name or self._settings.tls_secret_name
        middlewares = (spec.ingress_middlewares
                       if spec.ingress_middlewares is not None
                       else "catalyst-ws-embed-headers@kubernetescrd")
        ingress = k8s.V1Ingress(
            metadata=k8s.V1ObjectMeta(
                name=app_name,
                namespace=namespace,
                labels=pod_labels,
                annotations={
                    "traefik.ingress.kubernetes.io/router.entrypoints":
                        self._settings.traefik_entrypoint,
                    "traefik.ingress.kubernetes.io/router.tls": "true",
                    **({"traefik.ingress.kubernetes.io/router.middlewares": middlewares}
                       if middlewares else {}),
                },
            ),
            spec=k8s.V1IngressSpec(
                ingress_class_name="traefik",
                tls=[
                    k8s.V1IngressTLS(
                        hosts=[host],
                        secret_name=tls_secret,
                    )
                ],
                rules=[
                    k8s.V1IngressRule(
                        host=host,
                        http=k8s.V1HTTPIngressRuleValue(
                            paths=[
                                k8s.V1HTTPIngressPath(
                                    path="/",
                                    path_type="Prefix",
                                    backend=k8s.V1IngressBackend(
                                        service=k8s.V1IngressServiceBackend(
                                            name=app_name,
                                            port=k8s.V1ServiceBackendPort(number=80),
                                        )
                                    ),
                                )
                            ]
                        ),
                    )
                ],
            ),
        )

        if self._settings.dry_run:
            logger.info(
                "[dry-run] create_workspace_workload: ns=%s app=%s image=%s",
                namespace, app_name, spec.runtime_image,
            )
            return

        await self.load()
        await self._apps().create_namespaced_deployment(namespace=namespace, body=deployment)
        await self._core().create_namespaced_service(namespace=namespace, body=http_service)
        if create_ssh_service:
            try:
                await self._core().create_namespaced_service(
                    namespace=namespace, body=ssh_service)
            except ApiException as e:
                # 422 = pinned node port already allocated / out of range.
                # Fall back to auto-allocation; the READY poll re-reads the
                # real port and self-heals the persisted value.
                if ssh_nodeport and e.status in (409, 422):
                    logger.warning(
                        "SSH node port %s unavailable for %s; falling back to "
                        "auto-allocation", ssh_nodeport, spec.slug,
                    )
                    ssh_service.spec.ports[0].node_port = None
                    await self._core().create_namespaced_service(
                        namespace=namespace, body=ssh_service)
                else:
                    raise
        # Headless Agents skip the Ingress — only the ClusterIP Service is exposed.
        if spec.create_ingress:
            await self._net().create_namespaced_ingress(namespace=namespace, body=ingress)

    async def delete_workspace_workload(self, namespace: str, slug: str) -> None:
        """Remove Deployment, Services, and Ingress but keep the PVC.

        Mirrors CribPOC's ``stop_workspace``. The namespace itself is left
        in place so Start can recreate the workload against the same data.

        Every part is attempted; a refusal of the cluster is then raised, so
        that no caller records as gone what may still be running.
        """
        if self._settings.dry_run:
            return
        await self.load()
        failure: Optional[ApiException] = None
        app_name = names.workspace_app_name(slug)
        ssh_name = names.workspace_ssh_service_name(slug)
        for fn in (
            lambda: self._apps().delete_namespaced_deployment(app_name, namespace),
            # A deploy may be holding the volume (CAT-415).
            lambda: self._core().delete_namespaced_pod(
                names.workspace_deploy_pod_name(slug), namespace),
            lambda: self._core().delete_namespaced_service(app_name, namespace),
            lambda: self._core().delete_namespaced_service(ssh_name, namespace),
            lambda: self._net().delete_namespaced_ingress(app_name, namespace),
        ):
            try:
                await fn()
            except ApiException as e:
                if e.status != 404:
                    logger.warning("delete_workspace_workload: %s", e)
                    failure = failure or e
        if failure is not None:
            raise failure

    # ------------------------------------------------------------------
    # Headless Agent Runtime — run-to-completion Job (spec 0caa3c5e P1)
    # ------------------------------------------------------------------

    async def create_agent_job(
        self,
        namespace: str,
        spec: WorkspacePodSpec,
        *,
        timeout_seconds: int,
        prompt_cm_name: str,
        prompt_mount_dir: str,
        labels: dict[str, str] | None = None,
    ) -> None:
        """Create a headless run-to-completion Job for a batch Agent Runtime.

        Reuses the workspace container/env/init-container build but as a **Job**,
        not a Deployment: restartPolicy Never, backoffLimit 0, and
        ``activeDeadlineSeconds`` = the wall-clock budget (k8s kills the pod at
        expiry → the reconciler maps that to a ``timeout`` terminal state). No
        Service, no Ingress, no readiness probe, no PVC — the working copy lives
        on an ephemeral emptyDir and the prompt is mounted read-only from a
        ConfigMap. Nothing is exposed."""
        app_name = names.workspace_app_name(spec.slug)
        pod_labels = labels or names.workspace_labels(spec.slug)
        env, env_from = build_env_sources(spec)

        container = k8s.V1Container(
            name="workspace",
            image=spec.runtime_image,
            image_pull_policy="Always",
            env=env or None,
            env_from=env_from or None,
            resources=k8s.V1ResourceRequirements(
                requests={"cpu": str(spec.resources.cpus),
                          "memory": f"{spec.resources.memory_mb}Mi"},
                limits={"cpu": str(spec.resources.cpus),
                        "memory": f"{spec.resources.memory_mb}Mi"},
            ),
            volume_mounts=[
                k8s.V1VolumeMount(name="workspace-data", mount_path="/home/workspace"),
                k8s.V1VolumeMount(name="agent-prompt", mount_path=prompt_mount_dir,
                                  read_only=True),
            ],
            # The headless entrypoint writes the final output + exit code here;
            # the reconciler reads it from the pod's terminated state.
            termination_message_path="/dev/termination-log",
            termination_message_policy="File",
        )

        volumes = [
            k8s.V1Volume(name="workspace-data", empty_dir=k8s.V1EmptyDirVolumeSource()),
            k8s.V1Volume(name="agent-prompt",
                         config_map=k8s.V1ConfigMapVolumeSource(name=prompt_cm_name)),
        ]
        for vol_name, vol_spec in spec.extra_volumes:
            if "config_map" in vol_spec:
                volumes.append(k8s.V1Volume(
                    name=vol_name,
                    config_map=k8s.V1ConfigMapVolumeSource(**vol_spec["config_map"])))
            elif "secret" in vol_spec:
                volumes.append(k8s.V1Volume(
                    name=vol_name,
                    secret=k8s.V1SecretVolumeSource(**vol_spec["secret"])))
            elif "empty_dir" in vol_spec:
                volumes.append(k8s.V1Volume(name=vol_name,
                                            empty_dir=k8s.V1EmptyDirVolumeSource()))

        init_containers = [
            k8s.V1Container(
                name=ic.name, image=ic.image, command=ic.command,
                volume_mounts=[k8s.V1VolumeMount(name=v, mount_path=p)
                               for v, p in ic.volume_mounts],
            )
            for ic in spec.init_containers
        ]

        job = k8s.V1Job(
            metadata=k8s.V1ObjectMeta(name=app_name, namespace=namespace,
                                      labels=pod_labels),
            spec=k8s.V1JobSpec(
                backoff_limit=0,
                active_deadline_seconds=int(timeout_seconds),
                # Keep the finished pod around long enough for the reconciler to
                # capture its output/exit code before k8s GCs it.
                ttl_seconds_after_finished=3600,
                template=k8s.V1PodTemplateSpec(
                    metadata=k8s.V1ObjectMeta(labels=pod_labels),
                    spec=k8s.V1PodSpec(
                        restart_policy="Never",
                        containers=[container],
                        init_containers=init_containers or None,
                        volumes=volumes,
                        image_pull_secrets=[k8s.V1LocalObjectReference(
                            name=self._settings.registry_pull_secret)],
                        security_context=k8s.V1PodSecurityContext(
                            fs_group=1000, fs_group_change_policy="OnRootMismatch"),
                    ),
                ),
            ),
        )

        if self._settings.dry_run:
            logger.info("[dry-run] create_agent_job: ns=%s job=%s image=%s deadline=%ss",
                        namespace, app_name, spec.runtime_image, timeout_seconds)
            return
        await self.load()
        await self._batch().create_namespaced_job(namespace=namespace, body=job)

    async def delete_agent_job(self, namespace: str, app_name: str) -> None:
        """Delete a batch Agent Runtime's Job (+ its pods)."""
        if self._settings.dry_run:
            return
        await self.load()
        try:
            await self._batch().delete_namespaced_job(
                name=app_name, namespace=namespace, propagation_policy="Background")
        except ApiException as e:
            if e.status != 404:
                logger.warning("delete_agent_job(%s): %s", app_name, e)

    @staticmethod
    def _parse_agent_termination(msg: Optional[str]) -> tuple[Optional[str], Optional[int], str]:
        """Parse the headless entrypoint's terminationMessage:
        ``state=<s>\\nexit_code=<n>\\n---\\n<final output tail>`` → (state, code, body)."""
        if not msg:
            return None, None, ""
        state: Optional[str] = None
        code: Optional[int] = None
        body = msg
        lines = msg.splitlines()
        if lines and lines[0].startswith("state="):
            state = lines[0].split("=", 1)[1].strip() or None
            if len(lines) > 1 and lines[1].startswith("exit_code="):
                try:
                    code = int(lines[1].split("=", 1)[1].strip())
                except ValueError:
                    code = None
            if len(lines) > 2 and lines[2].strip() == "---":
                body = "\n".join(lines[3:])
        return state, code, body

    async def read_agent_job_status(self, namespace: str, app_name: str) -> dict[str, Any]:
        """Return the current state of a batch Agent Runtime's Job as
        ``{phase, exit_code, message}`` where phase is
        pending|running|completed|failed|timeout|missing and ``message`` is the
        captured final-output tail."""
        if self._settings.dry_run:
            return {"phase": "completed", "exit_code": 0, "message": ""}
        await self.load()
        try:
            job = await self._batch().read_namespaced_job(app_name, namespace)
        except ApiException as e:
            if e.status == 404:
                return {"phase": "missing"}
            raise

        conds = getattr(job.status, "conditions", None) or []
        deadline = any(getattr(c, "type", "") == "Failed"
                       and getattr(c, "status", "") == "True"
                       and getattr(c, "reason", "") == "DeadlineExceeded"
                       for c in conds)
        failed_cond = any(getattr(c, "type", "") == "Failed"
                          and getattr(c, "status", "") == "True" for c in conds)

        # Pull the pod's terminated container state for the authoritative exit
        # code + captured output.
        term = None
        pod_phase = None
        try:
            pods = await self._core().list_namespaced_pod(
                namespace=namespace, label_selector=f"job-name={app_name}")
            items = getattr(pods, "items", []) or []
            if items:
                pod = items[-1]
                pod_phase = getattr(getattr(pod, "status", None), "phase", None)
                cstatuses = getattr(pod.status, "container_statuses", None) or []
                for cs in cstatuses:
                    st = getattr(cs, "state", None)
                    if st and getattr(st, "terminated", None):
                        term = st.terminated
                        break
        except ApiException as e:
            logger.debug("read_agent_job_status pods(%s): %s", app_name, e)

        if term is not None:
            state, code, body = self._parse_agent_termination(getattr(term, "message", None))
            exit_code = code if code is not None else getattr(term, "exit_code", None)
            if state is None:
                if exit_code == 0:
                    state = "completed"
                elif exit_code in (124, 137) or deadline:
                    state = "timeout"
                else:
                    state = "failed"
            return {"phase": state, "exit_code": exit_code, "message": body}

        # No terminated container yet — infer from Job/pod status.
        if deadline:
            return {"phase": "timeout", "exit_code": 124, "message": ""}
        if pod_phase == "Running":
            return {"phase": "running", "exit_code": None, "message": ""}
        if failed_cond:
            return {"phase": "failed", "exit_code": None, "message": ""}
        return {"phase": "pending", "exit_code": None, "message": ""}

    # ------------------------------------------------------------------
    # Deployment inspection
    # ------------------------------------------------------------------

    async def read_workspace_deployment(self, namespace: str, slug: str) -> Optional[Any]:
        if self._settings.dry_run:
            return None
        await self.load()
        try:
            return await self._apps().read_namespaced_deployment(
                name=names.workspace_app_name(slug), namespace=namespace,
            )
        except ApiException as e:
            if e.status == 404:
                return None
            raise

    async def get_workspace_pv_name(self, namespace: str, slug: str) -> Optional[str]:
        """The bound PersistentVolume name for a Runtime's PVC — this is also the
        Longhorn volume name, used for snapshots (D11)."""
        if self._settings.dry_run:
            return None
        await self.load()
        try:
            pvc = await self._core().read_namespaced_persistent_volume_claim(
                name=names.workspace_app_name(slug), namespace=namespace)
            return getattr(getattr(pvc, "spec", None), "volume_name", None)
        except ApiException:
            return None

    async def restart_workspace_deployment(self, namespace: str, slug: str,
                                           stamp: str) -> None:
        """Rolling-restart the workspace Deployment (kubectl rollout restart
        equivalent) so a redeployed working copy on the PV is picked up (D6).
        ``replicas`` is always 1 here; naming it also brings back an
        application that a deploy had taken down (CAT-415)."""
        if self._settings.dry_run:
            return
        await self.load()
        patch = {"spec": {"replicas": 1, "template": {"metadata": {"annotations": {
            "catalyst.io/restartedAt": stamp}}}}}
        await self._apps().patch_namespaced_deployment(
            name=names.workspace_app_name(slug), namespace=namespace, body=patch)

    async def scale_workspace_deployment(self, namespace: str, slug: str,
                                         replicas: int) -> None:
        """Take the workspace pod down (0) or bring it back (1). The Deployment,
        its pod template and with it the injected credentials stay as they are."""
        if self._settings.dry_run:
            return
        await self.load()
        await self._apps().patch_namespaced_deployment(
            name=names.workspace_app_name(slug), namespace=namespace,
            body={"spec": {"replicas": replicas}})

    # ------------------------------------------------------------------
    # Deploy pod: the application's volume without the application (CAT-415)
    # ------------------------------------------------------------------

    async def create_deploy_pod(self, namespace: str, slug: str, deployment: Any, *,
                                ttl_seconds: int, node: Optional[str] = None) -> None:
        """A bare pod with the application's image and volume that only sleeps,
        so a deploy can run its scripts when the application's own container
        cannot stay up. ``deployment`` is the application's live Deployment.

        It carries the admin env vars (``envFrom``, for example a package
        index) but not the explicit ``env``, which holds the owner's
        credentials. Its label is not the application's: neither the
        application's Service nor its Deployment may select it."""
        template = deployment.spec.template.spec
        app = next(c for c in template.containers if c.name == "workspace")
        affinity = None
        if node:
            # The volume was attached there and the image is there already.
            affinity = k8s.V1Affinity(node_affinity=k8s.V1NodeAffinity(
                preferred_during_scheduling_ignored_during_execution=[
                    k8s.V1PreferredSchedulingTerm(weight=100, preference=k8s.V1NodeSelectorTerm(
                        match_expressions=[k8s.V1NodeSelectorRequirement(
                            key="kubernetes.io/hostname", operator="In", values=[node])]))]))
        pod = k8s.V1Pod(
            metadata=k8s.V1ObjectMeta(
                name=names.workspace_deploy_pod_name(slug), namespace=namespace,
                labels={"catalyst.io/deploy-pod": slug,
                        "app.kubernetes.io/managed-by": "catalyst-compute"}),
            spec=k8s.V1PodSpec(
                restart_policy="Never",
                active_deadline_seconds=ttl_seconds,
                automount_service_account_token=False,
                image_pull_secrets=template.image_pull_secrets,
                security_context=template.security_context,
                affinity=affinity,
                containers=[k8s.V1Container(
                    name="workspace",
                    image=app.image,
                    image_pull_policy=app.image_pull_policy,
                    command=["sh", "-c", "trap 'exit 0' TERM; sleep infinity & wait"],
                    env_from=app.env_from,
                    resources=app.resources,
                    volume_mounts=[k8s.V1VolumeMount(
                        name="workspace-data", mount_path="/home/workspace")],
                )],
                volumes=[v for v in template.volumes if v.name == "workspace-data"],
            ),
        )
        await self.load()
        await self._core().create_namespaced_pod(namespace=namespace, body=pod)

    async def read_deploy_pod(self, namespace: str, slug: str) -> Optional[Any]:
        if self._settings.dry_run:
            return None
        await self.load()
        try:
            return await self._core().read_namespaced_pod(
                name=names.workspace_deploy_pod_name(slug), namespace=namespace)
        except ApiException as e:
            if e.status == 404:
                return None
            raise

    async def delete_deploy_pod(self, namespace: str, slug: str) -> None:
        """Delete the deploy pod (idempotent). The volume is left untouched."""
        if self._settings.dry_run:
            return
        await self.load()
        try:
            await self._core().delete_namespaced_pod(
                name=names.workspace_deploy_pod_name(slug), namespace=namespace,
                grace_period_seconds=5)
        except ApiException as e:
            if e.status != 404:
                raise

    async def exec_in_deploy_pod(self, namespace: str, slug: str, command: list[str],
                                 stdin: Optional[str] = None) -> str:
        """:meth:`exec_in_workspace`, in the deploy pod."""
        await self.load()
        return await self._exec(
            namespace, names.workspace_deploy_pod_name(slug), command, "workspace", stdin)

    async def set_workspace_image(self, namespace: str, slug: str, image: str) -> None:
        """Roll the workspace container to a new image (Container version bump,
        D11). PV is retained; only the image changes."""
        if self._settings.dry_run:
            return
        await self.load()
        patch = {"spec": {"template": {"spec": {"containers": [
            {"name": "workspace", "image": image}]}}}}
        await self._apps().patch_namespaced_deployment(
            name=names.workspace_app_name(slug), namespace=namespace, body=patch)

    async def read_configmap_data(
        self, namespace: str, name: str
    ) -> Optional[dict[str, str]]:
        """Return a ConfigMap's data map, or None if it doesn't exist."""
        if self._settings.dry_run:
            return None
        await self.load()
        try:
            cm = await self._core().read_namespaced_config_map(
                name=name, namespace=namespace
            )
            return dict(cm.data or {})
        except ApiException as e:
            if e.status == 404:
                return None
            raise

    async def read_secret_keys(
        self, namespace: str, name: str
    ) -> Optional[list[str]]:
        """Return a Secret's data KEYS (never values), or None if absent."""
        if self._settings.dry_run:
            return None
        await self.load()
        try:
            sec = await self._core().read_namespaced_secret(
                name=name, namespace=namespace
            )
            return sorted((sec.data or {}).keys())
        except ApiException as e:
            if e.status == 404:
                return None
            raise

    async def read_ssh_nodeport(self, namespace: str, slug: str) -> Optional[int]:
        if self._settings.dry_run:
            return None
        await self.load()
        try:
            svc = await self._core().read_namespaced_service(
                name=names.workspace_ssh_service_name(slug), namespace=namespace,
            )
        except ApiException as e:
            if e.status == 404:
                return None
            raise
        for port in svc.spec.ports or []:
            if port.port == 22 and port.node_port:
                return port.node_port
        return None

    async def list_workspace_pods(self, namespace: str) -> list[Any]:
        if self._settings.dry_run:
            return []
        await self.load()
        pods = await self._core().list_namespaced_pod(
            namespace=namespace,
            label_selector=f"app={names.WORKSPACE_LABELS_APP}",
        )
        return list(pods.items)

    async def list_workspace_pvcs(self) -> list[Any]:
        """Return every PVC in the cluster labelled as a Catalyst workspace volume.

        Uses the ``app.kubernetes.io/managed-by=catalyst-compute`` label (set
        by the provisioner) so this picks up orphan PVCs too — their
        workspace DB row may be gone but the PVC can linger until cleanup.
        """
        if self._settings.dry_run:
            return []
        await self.load()
        pvcs = await self._core().list_persistent_volume_claim_for_all_namespaces(
            label_selector="app.kubernetes.io/managed-by=catalyst-compute",
        )
        return list(pvcs.items)

    async def read_persistent_volume(self, pv_name: str) -> Optional[Any]:
        """Read a PV by name (for workspace PVC backing info).

        Returns ``None`` if the PV doesn't exist; the caller should treat
        that as "not bound yet" rather than an error.
        """
        if self._settings.dry_run or not pv_name:
            return None
        await self.load()
        try:
            return await self._core().read_persistent_volume(name=pv_name)
        except ApiException as e:
            if e.status == 404:
                return None
            raise

    async def read_workspace_pod(
        self, namespace: str, slug: str,
    ) -> Optional[Any]:
        """Return the current pod object for a workspace, or ``None``.

        Scoped by the ``catalyst.io/workspace-slug`` label so we pick the
        right pod even during a rolling update when two ReplicaSets briefly
        coexist. Returns the newest by creation timestamp.
        """
        if self._settings.dry_run:
            return None
        await self.load()
        pods = await self._core().list_namespaced_pod(
            namespace=namespace,
            label_selector=f"catalyst.io/workspace-slug={slug}",
        )
        if not pods.items:
            return None
        return max(
            pods.items,
            key=lambda p: getattr(p.metadata, "creation_timestamp", None) or 0,
        )

    async def read_workspace_pod_events(
        self, namespace: str, slug: str,
    ) -> list[dict]:
        """Recent events for the workspace's pod(s), oldest first.

        Used to surface provisioning failures (FailedMount, FailedScheduling,
        FailedAttachVolume, …) that never appear in container statuses.
        Returns ``[{"type", "reason", "message"}]``; best-effort — an API
        error yields an empty list.
        """
        if self._settings.dry_run:
            return []
        try:
            await self.load()
            events = await self._core().list_namespaced_event(
                namespace=namespace,
                field_selector="involvedObject.kind=Pod",
            )
        except Exception as e:
            logger.debug("read_workspace_pod_events(%s): %s", namespace, e)
            return []
        app_name = names.workspace_app_name(slug)

        def _event_ts(ev) -> float:
            ts = (
                getattr(ev, "last_timestamp", None)
                or getattr(ev, "event_time", None)
                or getattr(getattr(ev, "metadata", None), "creation_timestamp", None)
            )
            return ts.timestamp() if hasattr(ts, "timestamp") else 0.0

        out = []
        for ev in sorted(events.items, key=_event_ts):
            obj_name = getattr(getattr(ev, "involved_object", None), "name", "") or ""
            if not obj_name.startswith(app_name):
                continue
            out.append({
                "type": getattr(ev, "type", "") or "",
                "reason": getattr(ev, "reason", "") or "",
                "message": getattr(ev, "message", "") or "",
                "ts": _event_ts(ev) or None,
            })
        return out

    # ------------------------------------------------------------------
    # Kaniko builds
    # ------------------------------------------------------------------

    async def submit_kaniko_build(
        self,
        *,
        runtime_slug: str,
        dockerfile: str,
        build_destination: str,
        additional_destinations: Optional[list[str]] = None,
    ) -> str:
        """Submit a Kaniko Job that builds a runtime image.

        Returns the Job name.
        """
        ns = self._settings.build_namespace
        cm_name = names.kaniko_dockerfile_cm_name(runtime_slug)
        job_name = names.kaniko_build_name(runtime_slug)

        await self.ensure_namespace(ns, labels={"app.kubernetes.io/part-of": "catalyst"})
        await self.apply_configmap(ns, cm_name, {"Dockerfile": dockerfile})

        if self._settings.dry_run:
            logger.info("[dry-run] submit_kaniko_build(%s)", job_name)
            return job_name

        await self.load()

        # Delete any stale job with the same name (can't patch Jobs meaningfully).
        try:
            await self._batch().delete_namespaced_job(
                name=job_name, namespace=ns, propagation_policy="Background"
            )
        except ApiException as e:
            if e.status != 404:
                raise

        if self._settings.kaniko_cache_enabled:
            # Registry-backed RUN-layer cache: repeat builds of heavy layers
            # (e.g. the AI images' pip installs) pull cached layers instead
            # of re-executing. Pushed with the same registry creds.
            cache_args = [
                "--cache=true",
                f"--cache-repo={self._settings.kaniko_cache_repo}",
            ]
        else:
            cache_args = ["--cache=false"]

        job = k8s.V1Job(
            metadata=k8s.V1ObjectMeta(name=job_name, namespace=ns),
            spec=k8s.V1JobSpec(
                ttl_seconds_after_finished=900,
                backoff_limit=0,
                template=k8s.V1PodTemplateSpec(
                    spec=k8s.V1PodSpec(
                        restart_policy="Never",
                        containers=[
                            k8s.V1Container(
                                name="kaniko",
                                image=self._settings.kaniko_image,
                                args=[
                                    "--dockerfile=/workspace/Dockerfile",
                                    f"--destination={build_destination}",
                                    *[
                                        f"--destination={d}"
                                        for d in (additional_destinations or [])
                                    ],
                                    *cache_args,
                                ],
                                volume_mounts=[
                                    k8s.V1VolumeMount(
                                        name="dockerfile",
                                        mount_path="/workspace",
                                    ),
                                    # Kaniko reads registry creds from here.
                                    k8s.V1VolumeMount(
                                        name="docker-config",
                                        mount_path="/kaniko/.docker",
                                    ),
                                ],
                            )
                        ],
                        volumes=[
                            k8s.V1Volume(
                                name="dockerfile",
                                config_map=k8s.V1ConfigMapVolumeSource(name=cm_name),
                            ),
                            k8s.V1Volume(
                                name="docker-config",
                                secret=k8s.V1SecretVolumeSource(
                                    secret_name="forgejo-registry-dockercfg"),
                            ),
                        ],
                    )
                ),
            ),
        )
        await self._batch().create_namespaced_job(namespace=ns, body=job)
        return job_name

    async def read_kaniko_build_status(self, runtime_slug: str) -> str:
        """Return one of: pending | building | complete | failed | unknown."""
        if self._settings.dry_run:
            return "complete"
        await self.load()
        job_name = names.kaniko_build_name(runtime_slug)
        try:
            job = await self._batch().read_namespaced_job(
                name=job_name, namespace=self._settings.build_namespace,
            )
        except ApiException as e:
            if e.status == 404:
                return "unknown"
            raise
        status = job.status
        if (status.succeeded or 0) > 0:
            return "complete"
        if (status.failed or 0) > 0:
            return "failed"
        if (status.active or 0) > 0:
            return "building"
        return "pending"

    async def read_kaniko_logs(self, runtime_slug: str, tail_lines: int = 100) -> str:
        if self._settings.dry_run:
            return ""
        await self.load()
        ns = self._settings.build_namespace
        job_name = names.kaniko_build_name(runtime_slug)
        pods = await self._core().list_namespaced_pod(
            namespace=ns, label_selector=f"job-name={job_name}",
        )
        if not pods.items:
            return "No build pod yet."
        pod_name = pods.items[0].metadata.name
        try:
            return await self._core().read_namespaced_pod_log(
                name=pod_name, namespace=ns, tail_lines=tail_lines,
            )
        except ApiException as e:
            return f"Failed to read logs: {e.reason}"

    # ------------------------------------------------------------------
    # Pod logs + metrics
    # ------------------------------------------------------------------

    async def read_workspace_logs(
        self, namespace: str, slug: str, tail_lines: int = 200,
        previous: bool = False,
    ) -> str:
        """Logs from the workspace container. ``previous=True`` returns the
        prior (crashed) container's logs — the pre-crash tail for D10."""
        if self._settings.dry_run:
            return ""
        await self.load()
        pods = await self.list_workspace_pods(namespace)
        target = next(
            (p for p in pods
             if (p.metadata.labels or {}).get("catalyst.io/workspace-slug") == slug),
            None,
        )
        if not target:
            return "No pod running."
        try:
            return await self._core().read_namespaced_pod_log(
                name=target.metadata.name,
                namespace=namespace,
                container="workspace",
                tail_lines=tail_lines,
                previous=previous,
            )
        except ApiException as e:
            return f"Failed to read logs: {e.reason}"

    async def stream_workspace_logs(
        self, namespace: str, slug: str, tail_lines: int = 200,
        timestamps: bool = False,
    ):
        """Async generator of log lines from the workspace container, following
        the stream until the container stops or the caller closes it (spec
        18a40ef3). Raises ``LookupError`` if no pod is running.

        Lines are decoded and newline-stripped. Chunks are split manually
        rather than via aiohttp's line iterator so a pathological single line
        longer than aiohttp's 64 KiB readline limit cannot kill the stream —
        oversized lines are flushed in ``LOG_LINE_FLUSH_BYTES`` slices.
        """
        if self._settings.dry_run:
            return
        await self.load()
        pods = await self.list_workspace_pods(namespace)
        target = next(
            (p for p in pods
             if (p.metadata.labels or {}).get("catalyst.io/workspace-slug") == slug),
            None,
        )
        if not target:
            raise LookupError("No pod running.")
        # _preload_content=False hands back the raw aiohttp response; no
        # _request_timeout means no total timeout, so the follow can outlive
        # aiohttp's 5-minute default for buffered calls.
        resp = await self._core().read_namespaced_pod_log(
            name=target.metadata.name,
            namespace=namespace,
            container="workspace",
            tail_lines=tail_lines,
            timestamps=timestamps,
            follow=True,
            _preload_content=False,
        )
        try:
            buf = b""
            async for chunk in resp.content.iter_any():
                buf += chunk
                while b"\n" in buf:
                    raw, buf = buf.split(b"\n", 1)
                    yield raw.decode("utf-8", "ignore")
                if len(buf) > LOG_LINE_FLUSH_BYTES:
                    yield buf[:LOG_LINE_FLUSH_BYTES].decode("utf-8", "ignore")
                    buf = buf[LOG_LINE_FLUSH_BYTES:]
            if buf:
                yield buf.decode("utf-8", "ignore")
        finally:
            resp.release()

    async def workspace_pod_metrics(self, namespace: str) -> dict[str, dict[str, float]]:
        """Pull CPU/memory usage for workspace pods from metrics-server.

        Keyed by workspace slug. Returns {} if metrics-server is unavailable.
        """
        if self._settings.dry_run:
            return {}
        await self.load()
        try:
            pod_metrics = await self._custom().list_namespaced_custom_object(
                group="metrics.k8s.io",
                version="v1beta1",
                namespace=namespace,
                plural="pods",
            )
        except ApiException:
            return {}

        out: dict[str, dict[str, float]] = {}
        for pm in pod_metrics.get("items", []):
            labels = pm.get("metadata", {}).get("labels", {})
            slug = labels.get("catalyst.io/workspace-slug")
            if not slug:
                continue
            cpu_total = 0.0
            mem_total = 0.0
            for c in pm.get("containers", []):
                cpu_total += parse_k8s_quantity(c.get("usage", {}).get("cpu", "0"))
                mem_total += parse_k8s_quantity(c.get("usage", {}).get("memory", "0"))
            out[slug] = {
                "cpu_cores": round(cpu_total, 4),
                "cpu_millicores": round(cpu_total * 1000, 1),
                "memory_mib": round(mem_total, 1),
            }
        return out

    async def cluster_metrics(self, include_pod_counts: bool = True) -> dict[str, Any]:
        """Aggregate cluster stats (capacity, usage, pod counts).

        ``include_pod_counts`` gates a cluster-wide
        ``list_pod_for_all_namespaces`` — a large, slow call (tens of seconds
        on a busy cluster) that only the background reconciler gauge and the
        admin dashboard need. Latency-sensitive callers (the landing-page
        cluster tiles /capacity, the /workspaces dashboard) pass ``False`` so
        the tiles don't time out behind the BFF (WS capacity-tiles fix)."""
        if self._settings.dry_run:
            return {
                "nodes": [], "nodes_ready": 0, "nodes_total": 0,
                "total_cpu_cores": 0.0, "used_cpu_cores": 0.0,
                "total_memory_gib": 0.0, "used_memory_gib": 0.0,
                "total_pods": 0, "workspace_pods": 0,
            }

        await self.load()
        result: dict[str, Any] = {
            "nodes": [], "nodes_ready": 0, "nodes_total": 0,
            "total_cpu_cores": 0.0, "used_cpu_cores": 0.0,
            "total_memory_gib": 0.0, "used_memory_gib": 0.0,
            "total_pods": 0, "workspace_pods": 0,
        }

        try:
            nodes = await self._core().list_node()
            result["nodes_total"] = len(nodes.items)
            for node in nodes.items:
                cpu_cap = parse_k8s_quantity(node.status.capacity.get("cpu", "0"))
                mem_cap = parse_k8s_quantity(node.status.capacity.get("memory", "0"))
                ready = any(
                    c.type == "Ready" and c.status == "True"
                    for c in (node.status.conditions or [])
                )
                if ready:
                    result["nodes_ready"] += 1
                result["total_cpu_cores"] += cpu_cap
                result["total_memory_gib"] += round(mem_cap / 1024, 2)
                result["nodes"].append({
                    "name": node.metadata.name,
                    "ready": ready,
                    "cpu_cores": cpu_cap,
                    "memory_gib": round(mem_cap / 1024, 2),
                })
        except ApiException as e:
            logger.warning("cluster_metrics: list_node failed: %s", e)

        try:
            node_metrics = await self._custom().list_cluster_custom_object(
                group="metrics.k8s.io", version="v1beta1", plural="nodes",
            )
            for nm in node_metrics.get("items", []):
                cpu_used = parse_k8s_quantity(nm.get("usage", {}).get("cpu", "0"))
                mem_used = parse_k8s_quantity(nm.get("usage", {}).get("memory", "0"))
                result["used_cpu_cores"] += cpu_used
                result["used_memory_gib"] += round(mem_used / 1024, 2)
                for n in result["nodes"]:
                    if n["name"] == nm.get("metadata", {}).get("name"):
                        n["used_cpu_cores"] = round(cpu_used, 3)
                        n["used_memory_gib"] = round(mem_used / 1024, 2)
        except ApiException as e:
            logger.warning("cluster_metrics: metrics.k8s.io/nodes failed: %s", e)

        result["used_cpu_cores"] = round(result["used_cpu_cores"], 3)
        result["used_memory_gib"] = round(result["used_memory_gib"], 2)
        result["total_memory_gib"] = round(result["total_memory_gib"], 2)

        if include_pod_counts:
            try:
                pods = await self._core().list_pod_for_all_namespaces()
                result["total_pods"] = len(pods.items)
                result["workspace_pods"] = sum(
                    1 for p in pods.items
                    if (p.metadata.labels or {}).get("app") == names.WORKSPACE_LABELS_APP
                )
            except ApiException as e:
                logger.warning("cluster_metrics: list_pod_for_all_namespaces failed: %s", e)

        return result

    # ------------------------------------------------------------------
    # Pod exec (for file browser + disk usage)
    # ------------------------------------------------------------------

    async def exec_in_workspace(
        self, namespace: str, slug: str, command: list[str], container: str = "workspace",
        stdin: Optional[str] = None,
    ) -> str:
        """Run a command in the workspace pod via ``exec`` API.

        ``stdin`` is for a secret: a command is visible in the process list and
        in the API server's request log, what it reads from stdin is not. It
        stays open afterwards, so the command must not read until end of file.

        Uses ``kubernetes_asyncio.stream.WsApiClient`` because the default
        ApiClient doesn't handle the websocket upgrade. Returns combined
        stdout+stderr as a string. Used by the file browser and ``df``.
        """
        if self._settings.dry_run:
            return ""
        await self.load()
        pods = await self.list_workspace_pods(namespace)
        target = next(
            (p for p in pods
             if (p.metadata.labels or {}).get("catalyst.io/workspace-slug") == slug
             and p.status.phase == "Running"),
            None,
        )
        if target is None:
            raise RuntimeError("Workspace pod is not running")
        return await self._exec(namespace, target.metadata.name, command, container, stdin)

    async def _exec(self, namespace: str, pod: str, command: list[str], container: str,
                    stdin: Optional[str] = None) -> str:
        ws_client = WsApiClient()
        try:
            core = k8s.CoreV1Api(ws_client)
            if stdin is not None:
                ws_cm = await core.connect_get_namespaced_pod_exec(
                    name=pod, namespace=namespace, command=command, container=container,
                    stderr=True, stdin=True, stdout=True, tty=False, _preload_content=False)
                out = b""
                async with ws_cm as ws:
                    await ws.send_bytes(b"\x00" + stdin.encode())
                    async for msg in ws:
                        # The first byte is the channel: 1 stdout, 2 stderr.
                        if isinstance(msg.data, bytes) and msg.data[:1] in (b"\x01", b"\x02"):
                            out += msg.data[1:]
                return out.decode("utf-8", "replace")
            return await core.connect_get_namespaced_pod_exec(
                name=pod,
                namespace=namespace,
                command=command,
                container=container,
                stderr=True, stdin=False, stdout=True, tty=False,
            )
        finally:
            await ws_client.close()

    @asynccontextmanager
    async def open_pod_exec_stream(
        self,
        namespace: str,
        slug: str,
        *,
        command: list[str],
        container: str = "workspace",
        tty: bool = True,
    ) -> AsyncIterator[Any]:
        """Open an interactive ``pod/exec`` WebSocket as an async context manager.

        Yields the aiohttp :class:`ClientWebSocketResponse` directly so the
        caller can use its ``receive()`` / ``send_bytes()`` interface. The
        k8s pod-exec subresource frames messages with a leading channel byte
        (0=stdin, 1=stdout, 2=stderr, 3=error, 4=resize) — the caller is
        responsible for prefixing/stripping these.

        On exit the underlying WsApiClient is closed. Safe to use from a
        FastAPI WebSocket handler that runs the full session inside the
        ``async with`` block.
        """
        if self._settings.dry_run:
            raise RuntimeError("Cannot open pod-exec stream in dry-run mode")
        await self.load()

        pods = await self.list_workspace_pods(namespace)
        target = next(
            (
                p for p in pods
                if (p.metadata.labels or {}).get("catalyst.io/workspace-slug") == slug
                and p.status.phase == "Running"
            ),
            None,
        )
        if target is None:
            raise RuntimeError("Workspace pod is not running")

        ws_client = WsApiClient()
        try:
            core = k8s.CoreV1Api(ws_client)
            # With _preload_content=False, kubernetes_asyncio's WsApiClient
            # returns aiohttp's _WSRequestContextManager *un-awaited* (see
            # kubernetes_asyncio.stream.ws_client.WsApiClient.request). We
            # must enter it as an async context manager to get the real
            # ClientWebSocketResponse — awaiting the outer coroutine alone
            # just hands back the context manager, which isn't async-iterable.
            ws_cm = await core.connect_get_namespaced_pod_exec(
                name=target.metadata.name,
                namespace=namespace,
                command=command,
                container=container,
                stderr=True, stdin=True, stdout=True, tty=tty,
                _preload_content=False,
            )
            async with ws_cm as ws:
                yield ws
        finally:
            await ws_client.close()


# ---------------------------------------------------------------------------
# Module-level singleton
# ---------------------------------------------------------------------------


_singleton: Optional[K8sClient] = None


def get_k8s_client() -> K8sClient:
    """Return a process-wide K8sClient instance (lazy-initialized)."""
    global _singleton
    if _singleton is None:
        _singleton = K8sClient()
    return _singleton


async def reset_k8s_client() -> None:
    """Test helper: close the singleton and drop the reference."""
    global _singleton
    if _singleton is not None:
        await _singleton.close()
    _singleton = None


# Re-export for convenience.
__all__ = [
    "ContainerResources",
    "EXEC_ERROR_CHANNEL",
    "EXEC_RESIZE_CHANNEL",
    "EXEC_STDERR_CHANNEL",
    "EXEC_STDIN_CHANNEL",
    "EXEC_STDOUT_CHANNEL",
    "InitContainerSpec",
    "K8sClient",
    "WorkspacePodSpec",
    "get_k8s_client",
    "parse_k8s_quantity",
    "reset_k8s_client",
]


# Silence F401 for json import kept for downstream modules that may re-export.
_ = json

"""Naming conventions for Compute module Kubernetes objects.

Centralizing these keeps CribPOC's ad-hoc ``f"ws-{id}"`` / ``f"ws-{id}-ssh"``
scattering out of the rest of the codebase and makes it trivial to rename
or prefix later.
"""

from __future__ import annotations

import re
import secrets

# Kubernetes resource names: lowercase RFC-1123 labels.
_SLUG_RE = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")


def generate_workspace_slug() -> str:
    """Generate a short random slug suitable for subdomains and k8s names.

    Uses 10 hex chars (40 bits) — collision space is plenty for realistic
    workspace counts and keeps URLs short.
    """
    return secrets.token_hex(5)


def is_valid_slug(slug: str) -> bool:
    """Validate a slug against RFC-1123 label rules (plus our max of 63)."""
    return bool(_SLUG_RE.match(slug))


def workspace_namespace(slug: str, prefix: str = "catalyst-ws-") -> str:
    """Namespace that houses a workspace's Deployment/Service/Ingress/PVC."""
    return f"{prefix}{slug}"


def workspace_app_name(slug: str) -> str:
    """Name reused across Deployment / Service / Ingress / PVC."""
    return f"ws-{slug}"


def workspace_ssh_service_name(slug: str) -> str:
    return f"ws-{slug}-ssh"


def workspace_packages_cm_name(slug: str) -> str:
    """ConfigMap holding the workspace's requirements.txt for init-container."""
    return f"ws-pkg-{slug}"


def workspace_token_secret_name(slug: str) -> str:
    """Secret holding Jupyter token / code-server password."""
    return f"ws-token-{slug}"


def workspace_envvars_cm_name(slug: str) -> str:
    """Per-instance ConfigMap holding resolved PLAIN admin env vars,
    mounted via envFrom (WS spec 2e20b90c)."""
    return f"envvars-{slug}"


def workspace_envvars_secret_name(slug: str) -> str:
    """Per-instance Secret holding resolved SECRET admin env vars, mounted
    via envFrom. Per-instance (not namespace-wide) to avoid cross-project
    leak; deleted with the instance, rotated on resume."""
    return f"envvars-{slug}"


def workspace_ingress_host(slug: str, domain: str) -> str:
    """Host used in the workspace's Ingress rule."""
    return f"ws-{slug}.{domain}"


def workspace_url(slug: str, domain: str, scheme: str = "https") -> str:
    """Public URL where a user reaches the workspace."""
    return f"{scheme}://{workspace_ingress_host(slug, domain)}"


def kaniko_build_name(runtime_slug: str) -> str:
    """Kaniko Job name for building a runtime image."""
    return f"build-{runtime_slug}"


def kaniko_dockerfile_cm_name(runtime_slug: str) -> str:
    """ConfigMap containing the Dockerfile for a Kaniko build."""
    return f"dockerfile-{runtime_slug}"


def runtime_image(slug: str, registry: str, tag: str = "latest") -> str:
    """Image reference for a built/imported runtime."""
    return f"{registry}/workspace-{slug}:{tag}"


# Labels applied to all workspace objects so we can list / query them easily.
WORKSPACE_LABELS_APP = "catalyst-workspace"


def workspace_labels(slug: str, extra: dict[str, str] | None = None) -> dict[str, str]:
    """Standard labels for objects belonging to a workspace."""
    labels = {
        "app.kubernetes.io/part-of": "catalyst",
        "app.kubernetes.io/component": "workspace",
        "app.kubernetes.io/managed-by": "catalyst-compute",
        "app": WORKSPACE_LABELS_APP,
        "catalyst.io/workspace-slug": slug,
    }
    if extra:
        labels.update(extra)
    return labels

"""Existing Kubernetes Secrets an application reads by name (CAT-327).

Another product, such as Isotope, writes a Secret into an application's
namespace. The caller gives Foundry only its name; the Secret is mounted with
``envFrom`` and its content is never read here, logged or returned.

The namespace also holds Secrets of the platform itself: copies of the
wildcard certificates with their private key, the registry login, the
Runtime's token and its project variables. Naming one of those would hand it
to the application's code, so they are refused by name and by type.
"""

from __future__ import annotations

import re
from typing import Any, Iterable, Optional

MAX_SECRET_NAMES = 10

# RFC 1123 subdomain, the rule Kubernetes has for a Secret's name.
_NAME = re.compile(r"[a-z0-9]([-a-z0-9]*[a-z0-9])?(\.[a-z0-9]([-a-z0-9]*[a-z0-9])?)*")

# Per-Runtime Secrets of the provisioner: names.workspace_token_secret_name and
# names.workspace_envvars_secret_name.
_PLATFORM_PREFIXES = ("ws-token-", "envvars-")

# Certificates, registry logins, service account tokens, Helm releases.
_REFUSED_TYPE_PREFIXES = ("kubernetes.io/", "helm.sh/")


class SecretNameError(ValueError):
    """A Secret an application may not reference. The text names no content."""


def check_secret_names(values: Iterable[str], settings: Any = None) -> list[str]:
    """The names, in order. Raises :class:`SecretNameError`."""
    if settings is None:
        from core.compute.config import get_compute_settings
        settings = get_compute_settings()
    platform = {settings.tls_secret_name, settings.apps_tls_secret_name,
                settings.registry_pull_secret}
    out: list[str] = []
    for name in values:
        if len(name) > 253 or not _NAME.fullmatch(name):
            raise SecretNameError(
                "a Secret's name is lower case letters, digits, '-' and '.', at most 253 characters")
        if name in platform or name.startswith(_PLATFORM_PREFIXES):
            raise SecretNameError(f"Secret '{name}' belongs to the platform and cannot be referenced")
        if name in out:
            raise SecretNameError(f"Secret '{name}' is given twice")
        out.append(name)
    if len(out) > MAX_SECRET_NAMES:
        raise SecretNameError(f"at most {MAX_SECRET_NAMES} Secrets can be referenced")
    return out


def check_secret_type(name: str, secret_type: Optional[str]) -> None:
    """Refuse a Secret whose type says it is a platform credential. ``None``:
    it does not exist yet, and the application waits for it."""
    if secret_type and secret_type.startswith(_REFUSED_TYPE_PREFIXES):
        raise SecretNameError(
            f"Secret '{name}' has type {secret_type} and cannot be referenced")

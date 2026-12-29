"""Keeps the Runtimes' copies of the wildcard certificates current (CAT-407).

An Ingress needs its certificate in its own namespace, so create and start copy
it there (``K8sClient.copy_secret``). cert-manager renews only the original.
"""

from __future__ import annotations

import base64
import logging
from typing import TYPE_CHECKING, Any

from cryptography import x509

if TYPE_CHECKING:
    from core.compute.config import ComputeSettings
    from core.compute.k8s_client import K8sClient

logger = logging.getLogger(__name__)


def certificate_names(settings: "ComputeSettings") -> list[str]:
    return list(dict.fromkeys(
        n for n in (settings.tls_secret_name, settings.apps_tls_secret_name) if n))


async def refresh_tls_copies(k8s: "K8sClient", settings: "ComputeSettings") -> tuple[int, int]:
    """Bring every copy that differs from its original up to date. Returns
    (updated, failed); one failure does not stop the others."""
    copies = await k8s.list_tls_copies(settings.system_namespace)
    updated = failed = 0
    for name in certificate_names(settings):
        mine = [c for c in copies if c.metadata.name == name]
        if not mine:
            continue
        try:
            data = await k8s.read_tls_secret(settings.system_namespace, name)
        except Exception as e:
            logger.warning("certificate copies: original %s not usable: %s", name, _reason(e))
            failed += 1
            continue
        for copy in mine:
            if copy.data == data:
                continue
            try:
                updated += bool(await k8s.replace_tls_copy(copy, data))
            except Exception as e:
                logger.warning("certificate copies: %s/%s not updated: %s",
                               copy.metadata.namespace, name, _reason(e))
                failed += 1
    return updated, failed


async def earliest_expiry(k8s: "K8sClient", settings: "ComputeSettings") -> dict[str, float]:
    """Unix time at which the first copy of each certificate expires; +Inf
    without copies, 0 when a copy cannot be read as a certificate."""
    expiry = {name: float("inf") for name in certificate_names(settings)}
    for copy in await k8s.list_tls_copies(settings.system_namespace):
        name = copy.metadata.name
        if name in expiry:
            expiry[name] = min(expiry[name], _not_after(copy))
    return expiry


def _not_after(secret: Any) -> float:
    try:
        # The first certificate in the chain is the one that names the host.
        pem = base64.b64decode((secret.data or {})["tls.crt"])
        return x509.load_pem_x509_certificate(pem).not_valid_after_utc.timestamp()
    except (KeyError, ValueError):
        return 0.0


def _reason(e: Exception) -> str:
    """Never the message of an API error: it can repeat the Secret it refused."""
    status = getattr(e, "status", None)
    return f"{type(e).__name__} {status}" if status else type(e).__name__

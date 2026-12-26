"""Tenant checks and issuer building (spec §4; port of Kobe issuer.ts).

Entra issuers are built from the directory (tenant) id, never typed. A
multi-tenant authority (``common``, ``organizations``, ``consumers``) or the
``{tenantid}`` placeholder is refused, so a token from another tenant can never
be accepted.
"""

from __future__ import annotations

import re

from core.sso.errors import SsoConfigError

MULTI_TENANT_SEGMENTS = frozenset({"common", "organizations", "consumers"})
_GUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")

_MESSAGES = {
    "multi_tenant_issuer": (
        "Catalyst accepts only a tenant-specific issuer: common, organizations and consumers "
        "let any tenant sign in."
    ),
    "invalid_tenant": "Give the directory (tenant) ID: a GUID from the app registration's Overview.",
}


def check_tenant_id(raw: object) -> str:
    """The normalised (lower-case) tenant GUID, or raise ``SsoConfigError``."""
    if not isinstance(raw, str):
        raise SsoConfigError("invalid_tenant", _MESSAGES["invalid_tenant"])
    tenant = raw.strip().lower()
    if tenant in MULTI_TENANT_SEGMENTS or "{" in tenant or "}" in tenant or "%7b" in tenant:
        raise SsoConfigError("multi_tenant_issuer", _MESSAGES["multi_tenant_issuer"])
    if not _GUID.match(tenant):
        raise SsoConfigError("invalid_tenant", _MESSAGES["invalid_tenant"])
    return tenant


def is_valid_tenant(raw: object) -> bool:
    try:
        check_tenant_id(raw)
    except SsoConfigError:
        return False
    return True


def build_issuer(authority: str, tenant_id: str) -> str:
    """``<authority>/<tenant lower>/v2.0`` after the tenant checks."""
    return f"{authority.rstrip('/')}/{check_tenant_id(tenant_id)}/v2.0"

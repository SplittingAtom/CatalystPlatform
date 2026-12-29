"""Provider configuration service (spec §4; CAT-298).

Validation beyond field shapes: tenant GUID / multi-tenant refusal, discovery
against the built issuer, Fernet sealing of the client secret, the
identity-settings lock and the secret-managed read-only rule.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Optional

from core.sso.config import SsoConfig
from core.sso.discovery import DiscoveryCache
from core.sso.errors import SsoConfigError
from core.sso.issuer import build_issuer, check_tenant_id
from core.sso.mapping import seed_default_mappings
from core.sso.models import Provider
from core.sso.sealing import sealer_from_key
from core.sso.sessions import purge_provider

logger = logging.getLogger(__name__)

_DISCOVERY_MESSAGES = {
    "issuer_mismatch": "The tenant's discovery document names a different issuer.",
    "unreachable": "Microsoft Entra ID could not be reached from the API.",
    "recently_unreachable": "Microsoft Entra ID could not be reached from the API (retry in a minute).",
}
# Fields a secret-managed provider still lets an admin change.
_SECRET_MANAGED_EDITABLE = frozenset({"enabled"})


def client_secret_for(provider: Provider, config: SsoConfig) -> Optional[str]:
    """The client secret in memory: from the Secret, or decrypted from the row."""
    if provider.managed_by == "secret":
        spec = config.secret_provider(provider.slug)
        return spec.client_secret if spec else None
    if not provider.client_secret_enc or not config.encryption_key:
        return None
    try:
        return sealer_from_key(config.encryption_key).decrypt_secret(provider.client_secret_enc)
    except SsoConfigError:
        return None


def provider_view(provider: Provider, config: SsoConfig, linked_identities: int) -> dict[str, Any]:
    """Admin view: every config field, never the secret."""
    return {
        "id": provider.id, "slug": provider.slug, "display_name": provider.display_name,
        "kind": provider.kind, "tenant_id": provider.tenant_id, "client_id": provider.client_id,
        "client_secret_set": client_secret_for(provider, config) is not None,
        "access_claim": provider.access_claim, "require_mfa": provider.require_mfa,
        "acrs_value": provider.acrs_value, "allowed_email_domains": list(provider.allowed_email_domains),
        "jit_provisioning": provider.jit_provisioning, "max_session_hours": provider.max_session_hours,
        "enabled": provider.enabled, "managed_by": provider.managed_by,
        "redirect_uri": config.redirect_uri(provider.slug), "linked_identities": linked_identities,
        "created_at": provider.created_at.isoformat() if provider.created_at else None,
        "updated_at": provider.updated_at.isoformat() if provider.updated_at else None,
    }


async def check_discovery(cache: DiscoveryCache, config: SsoConfig, tenant_id: str) -> None:
    """Raise ``SsoConfigError(discovery_failed)`` with the reason."""
    issuer = build_issuer(config.authority, tenant_id)
    try:
        await cache.discover(issuer, config.allow_test_http, use_cache=False)
    except ValueError as exc:
        check = str(exc)
        raise SsoConfigError("discovery_failed",
                             _DISCOVERY_MESSAGES.get(check, f"Discovery failed ({check}).")) from None


async def create_provider(store: Any, cache: DiscoveryCache, config: SsoConfig,
                          fields: dict[str, Any], actor_id: Optional[str]) -> Provider:
    sealer = sealer_from_key(config.encryption_key)
    tenant = check_tenant_id(fields["tenant_id"])
    if await asyncio.to_thread(store.get_provider_by_slug, fields["slug"]) is not None:
        raise SsoConfigError("slug_taken", "A provider with this slug already exists.", 409)
    await check_discovery(cache, config, tenant)
    row = {k: v for k, v in fields.items() if k != "client_secret"}
    row.update(tenant_id=tenant, client_secret_enc=sealer.encrypt_secret(fields["client_secret"]),
               managed_by="console")
    first = await asyncio.to_thread(store.count_providers) == 0
    provider = await asyncio.to_thread(store.create_provider, row, actor_id)
    if first:
        await asyncio.to_thread(seed_default_mappings, store, provider.id, actor_id)
    return provider


async def _validated_changes(store: Any, cache: DiscoveryCache, config: SsoConfig, current: Provider,
                             changes: dict[str, Any]) -> dict[str, Any]:
    changes = dict(changes)
    if current.managed_by == "secret" and set(changes) - _SECRET_MANAGED_EDITABLE:
        raise SsoConfigError("managed_by_secret",
                             "This provider comes from a Kubernetes Secret: only enabled and mappings "
                             "can change here.", 409)
    if "tenant_id" in changes:
        tenant = check_tenant_id(changes["tenant_id"])
        if tenant != current.tenant_id:
            if await asyncio.to_thread(store.count_identities, current.id) > 0:
                raise SsoConfigError("identity_settings_locked",
                                     "The tenant can't change while identities are linked.", 409)
            await check_discovery(cache, config, tenant)
        changes["tenant_id"] = tenant
    if "client_secret" in changes:
        secret = changes.pop("client_secret")
        if secret:
            changes["client_secret_enc"] = sealer_from_key(config.encryption_key).encrypt_secret(secret)
    return changes


async def update_provider(store: Any, cache: DiscoveryCache, config: SsoConfig, provider_id: str,
                          changes: dict[str, Any], actor_id: Optional[str]) -> Provider:
    current = await asyncio.to_thread(store.get_provider, provider_id)
    if current is None:
        raise SsoConfigError("not_found", "Provider not found.", 404)
    validated = await _validated_changes(store, cache, config, current, changes)
    updated = await asyncio.to_thread(store.update_provider, provider_id, validated, actor_id)
    if updated is None:
        raise SsoConfigError("not_found", "Provider not found.", 404)
    if current.enabled and not updated.enabled:
        await asyncio.to_thread(purge_provider, store, provider_id, "provider_disabled", actor_id)
    return updated


async def delete_provider(store: Any, provider_id: str, actor_id: Optional[str]) -> None:
    current = await asyncio.to_thread(store.get_provider, provider_id)
    if current is None:
        raise SsoConfigError("not_found", "Provider not found.", 404)
    if await asyncio.to_thread(store.count_identities, provider_id) > 0:
        raise SsoConfigError("identities_linked", "Unlink every identity before deleting the provider.", 409)
    await asyncio.to_thread(purge_provider, store, provider_id, "provider_deleted", actor_id)
    await asyncio.to_thread(store.delete_provider, provider_id, actor_id)

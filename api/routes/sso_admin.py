"""SSO administration (super admin) and self-service identity routes (CAT-298, CAT-300, CAT-301).

Errors are ``{"detail": {"code", "message"}}``. Secrets are never returned.
"""

from __future__ import annotations

import asyncio
import re
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field, field_validator

from api.middleware.auth import get_current_user
from api.middleware.permissions import require_super_admin
from api.routes import sso_common as common
from core.sso import providers as provider_service
from core.sso.errors import SsoConfigError
from core.sso.linking import can_unlink
from core.sso.mapping import is_group_mappable
from core.sso.sessions import purge_user_provider
from models.auth import CurrentUser

router = APIRouter(prefix="/auth/sso", tags=["Single sign-on admin"])

_SLUG = r"^[a-z][a-z0-9-]{1,39}$"
_DOMAIN = re.compile(r"^(?=.{1,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")


def _domains(value: Optional[list[str]]) -> Optional[list[str]]:
    if value is None:
        return None
    clean = [d.strip().lower() for d in value if d and d.strip()]
    for domain in clean:
        if not _DOMAIN.match(domain):
            raise ValueError(f"invalid domain: {domain[:64]}")
    return sorted(set(clean))


class ProviderFields(BaseModel):
    display_name: Optional[str] = Field(None, min_length=1, max_length=100)
    tenant_id: Optional[str] = Field(None, max_length=64)
    client_id: Optional[str] = Field(None, min_length=1, max_length=255)
    client_secret: Optional[str] = Field(None, min_length=1, max_length=1024)
    access_claim: Optional[str] = Field(None, pattern=r"^(roles|groups)$")
    require_mfa: Optional[bool] = None
    acrs_value: Optional[str] = Field(None, pattern=r"^[A-Za-z0-9._-]{1,20}$")
    allowed_email_domains: Optional[list[str]] = Field(None, max_length=50)
    jit_provisioning: Optional[bool] = None
    max_session_hours: Optional[int] = Field(None, ge=1, le=720)
    enabled: Optional[bool] = None

    @field_validator("allowed_email_domains")
    @classmethod
    def _check_domains(cls, value: Optional[list[str]]) -> Optional[list[str]]:
        return _domains(value)


class ProviderCreate(ProviderFields):
    slug: str = Field(..., pattern=_SLUG)
    display_name: str = Field(..., min_length=1, max_length=100)
    tenant_id: str = Field(..., max_length=64)
    client_id: str = Field(..., min_length=1, max_length=255)
    client_secret: str = Field(..., min_length=1, max_length=1024)


class MappingCreate(BaseModel):
    claim_value: str = Field(..., min_length=1, max_length=255)
    group_id: UUID


class ExpectedLinkRequest(BaseModel):
    provider_id: UUID


class TakeOverRequest(BaseModel):
    user_id: UUID
    group_id: UUID


_NIL_UUID = UUID(int=0)


def _uid(user: CurrentUser) -> Optional[str]:
    """Actor id for audit/created_by (None for service accounts and the anonymous user)."""
    if not user or user.is_service_account or user.id == _NIL_UUID:
        return None
    return str(user.id)


def _set_fields(body: BaseModel) -> dict:
    """Fields the client sent; null means "unset" except max_session_hours (null = no cap)."""
    return {k: v for k, v in body.model_dump(exclude_unset=True).items()
            if v is not None or k == "max_session_hours"}


async def _view(repo, provider) -> dict:
    count = await asyncio.to_thread(repo.count_identities, provider.id)
    return provider_service.provider_view(provider, common.get_config(), count)


async def _provider_or_404(repo, provider_id: UUID):
    provider = await asyncio.to_thread(repo.get_provider, str(provider_id))
    if provider is None:
        raise common.http_error(404, "not_found", "Provider not found.")
    return provider


# -- providers -------------------------------------------------------------------
@router.get("/admin/providers")
async def admin_list_providers(user: CurrentUser = Depends(require_super_admin)):
    repo, config = common.get_repo(), common.get_config()
    providers = await asyncio.to_thread(repo.list_providers)
    counts = await asyncio.to_thread(repo.identity_counts)
    return {"providers": [provider_service.provider_view(p, config, counts.get(p.id, 0)) for p in providers],
            "sso_enabled": config.enabled, "encryption_key_configured": bool(config.encryption_key)}


@router.post("/admin/providers", status_code=201)
async def admin_create_provider(body: ProviderCreate, user: CurrentUser = Depends(require_super_admin)):
    repo = common.get_repo()
    try:
        provider = await provider_service.create_provider(
            repo, common.get_cache(), common.get_config(), _set_fields(body), _uid(user))
    except SsoConfigError as exc:
        common.raise_config_error(exc)
    return await _view(repo, provider)


@router.patch("/admin/providers/{provider_id}")
async def admin_update_provider(provider_id: UUID, body: ProviderFields,
                                user: CurrentUser = Depends(require_super_admin)):
    repo = common.get_repo()
    changes = _set_fields(body)
    try:
        provider = await provider_service.update_provider(
            repo, common.get_cache(), common.get_config(), str(provider_id), changes, _uid(user))
    except SsoConfigError as exc:
        common.raise_config_error(exc)
    return await _view(repo, provider)


@router.delete("/admin/providers/{provider_id}")
async def admin_delete_provider(provider_id: UUID, user: CurrentUser = Depends(require_super_admin)):
    try:
        await provider_service.delete_provider(common.get_repo(), str(provider_id), _uid(user))
    except SsoConfigError as exc:
        common.raise_config_error(exc)
    return {"success": True}


@router.post("/admin/providers/{provider_id}/test")
async def admin_test_provider(provider_id: UUID, user: CurrentUser = Depends(require_super_admin)):
    provider = await _provider_or_404(common.get_repo(), provider_id)
    try:
        await provider_service.check_discovery(common.get_cache(), common.get_config(), provider.tenant_id)
    except SsoConfigError as exc:
        return {"ok": False, "code": exc.code, "message": exc.message}
    return {"ok": True}


# -- mappings ----------------------------------------------------------------------
@router.get("/admin/providers/{provider_id}/mappings")
async def admin_list_mappings(provider_id: UUID, user: CurrentUser = Depends(require_super_admin)):
    repo = common.get_repo()
    await _provider_or_404(repo, provider_id)
    rows = await asyncio.to_thread(repo.list_mappings, str(provider_id))
    return {"mappings": [_mapping_view(r) for r in rows]}


def _mapping_view(row: dict) -> dict:
    return {"id": str(row["id"]), "provider_id": str(row["provider_id"]), "claim_value": row["claim_value"],
            "group_id": str(row["group_id"]), "group_name": row.get("group_name"),
            "created_at": row["created_at"].isoformat() if row.get("created_at") else None}


@router.post("/admin/providers/{provider_id}/mappings", status_code=201)
async def admin_create_mapping(provider_id: UUID, body: MappingCreate,
                               user: CurrentUser = Depends(require_super_admin)):
    repo = common.get_repo()
    await _provider_or_404(repo, provider_id)
    group_id = str(body.group_id)
    if not await asyncio.to_thread(repo.group_exists, group_id):
        raise common.http_error(400, "group_not_found", "Group not found.")
    if not await asyncio.to_thread(is_group_mappable, repo, group_id):
        raise common.http_error(409, "mapping_escalation",
                                "Mappings can't grant administrator or user-management rights.")
    row = await asyncio.to_thread(repo.create_mapping, str(provider_id), body.claim_value.strip(),
                                  group_id, _uid(user))
    if row is None:
        raise common.http_error(409, "mapping_exists", "This mapping already exists.")
    rows = await asyncio.to_thread(repo.list_mappings, str(provider_id))
    return _mapping_view(next((r for r in rows if str(r["id"]) == str(row["id"])), row))


@router.delete("/admin/providers/{provider_id}/mappings/{mapping_id}")
async def admin_delete_mapping(provider_id: UUID, mapping_id: UUID,
                               user: CurrentUser = Depends(require_super_admin)):
    if not await asyncio.to_thread(common.get_repo().delete_mapping, str(provider_id), str(mapping_id), _uid(user)):
        raise common.http_error(404, "not_found", "Mapping not found.")
    return {"success": True}


# -- users' identities -------------------------------------------------------------
async def _identities_view(repo, user_id: str) -> dict:
    user = await asyncio.to_thread(repo.get_sso_user, user_id)
    if user is None:
        raise common.http_error(404, "not_found", "User not found.")
    identities = await asyncio.to_thread(repo.list_identities, user_id)
    links = await asyncio.to_thread(repo.open_expected_links, user_id)
    iso = lambda v: v.isoformat() if v else None  # noqa: E731
    return {
        "identities": [{"provider_id": str(i["provider_id"]), "provider_name": i["provider_name"],
                        "linked_via": i["linked_via"], "linked_at": iso(i["linked_at"]),
                        "last_sign_in_at": iso(i["last_sign_in_at"])} for i in identities],
        "expected_links": [{"provider_id": str(x["provider_id"]), "expires_at": iso(x["expires_at"])}
                           for x in links],
        "is_idp_managed": user.is_idp_managed,
        "setup_super_admin": user.setup_super_admin,
    }


async def _unlink(repo, user_id: str, provider_id: str, actor_id: Optional[str]) -> dict:
    user = await asyncio.to_thread(repo.get_sso_user, user_id)
    if user is None:
        raise common.http_error(404, "not_found", "User not found.")
    identities = await asyncio.to_thread(repo.list_identities, user_id)
    if not any(str(i["provider_id"]) == provider_id for i in identities):
        raise common.http_error(404, "not_found", "No identity is linked for this provider.")
    if not can_unlink(user, len(identities)):
        raise common.http_error(409, "only_sign_in_method", "This is the account's only way to sign in.")
    await asyncio.to_thread(purge_user_provider, repo, user_id, provider_id, actor_id)
    await asyncio.to_thread(repo.delete_identity, user_id, provider_id, actor_id)
    return {"success": True}


@router.get("/admin/users/{user_id}/identities")
async def admin_user_identities(user_id: UUID, user: CurrentUser = Depends(require_super_admin)):
    return await _identities_view(common.get_repo(), str(user_id))


@router.post("/admin/users/{user_id}/expected-link", status_code=201)
async def admin_expect_link(user_id: UUID, body: ExpectedLinkRequest,
                            user: CurrentUser = Depends(require_super_admin)):
    repo = common.get_repo()
    target = await asyncio.to_thread(repo.get_sso_user, str(user_id))
    if target is None:
        raise common.http_error(404, "not_found", "User not found.")
    if target.setup_super_admin:
        raise common.http_error(409, "break_glass_account",
                                "The setup super admin stays a local password account.")
    if not target.is_active:
        raise common.http_error(409, "deactivated", "The user is deactivated.")
    await _provider_or_404(repo, body.provider_id)
    identities = await asyncio.to_thread(repo.list_identities, str(user_id))
    if any(str(i["provider_id"]) == str(body.provider_id) for i in identities):
        raise common.http_error(409, "already_linked", "The user is already linked at this provider.")
    row = await asyncio.to_thread(repo.create_expected_link, str(body.provider_id), str(user_id), _uid(user))
    return {"provider_id": str(row["provider_id"]),
            "expires_at": row["expires_at"].isoformat() if row.get("expires_at") else None}


@router.delete("/admin/users/{user_id}/expected-link")
async def admin_withdraw_expected_link(user_id: UUID, provider_id: UUID = Query(...),
                                       user: CurrentUser = Depends(require_super_admin)):
    if not await asyncio.to_thread(common.get_repo().delete_expected_link, str(provider_id), str(user_id),
                                   _uid(user)):
        raise common.http_error(404, "not_found", "No open expected link.")
    return {"success": True}


@router.delete("/admin/users/{user_id}/identities/{provider_id}")
async def admin_unlink(user_id: UUID, provider_id: UUID, user: CurrentUser = Depends(require_super_admin)):
    return await _unlink(common.get_repo(), str(user_id), str(provider_id), _uid(user))


@router.post("/admin/memberships/take-over")
async def admin_take_over(body: TakeOverRequest, user: CurrentUser = Depends(require_super_admin)):
    if not await asyncio.to_thread(common.get_repo().take_over_membership, str(body.user_id),
                                   str(body.group_id), _uid(user)):
        raise common.http_error(404, "not_found", "No IdP-managed membership to take over.")
    return {"success": True}


# -- self ----------------------------------------------------------------------------
def _self_id(user: CurrentUser) -> str:
    if user.is_service_account:
        raise common.http_error(403, "not_a_user", "Service accounts have no sign-in methods.")
    return str(user.id)


@router.get("/me/identities")
async def my_identities(user: CurrentUser = Depends(get_current_user)):
    return await _identities_view(common.get_repo(), _self_id(user))


@router.delete("/me/identities/{provider_id}")
async def my_unlink(provider_id: UUID, user: CurrentUser = Depends(get_current_user)):
    user_id = _self_id(user)
    return await _unlink(common.get_repo(), user_id, str(provider_id), user_id)

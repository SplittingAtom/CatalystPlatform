"""MCP sign-in administration (super admin): resources and pre-registered clients (CAT-355).

A resource is an MCP server a token can be issued for. Its address is the
token's audience and must equal the server's public address exactly, so it is
entered here, per deployment, and never guessed.

Errors are ``{"detail": {"code", "message"}}``.
"""

from __future__ import annotations

import asyncio
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

from api.middleware.permissions import require_super_admin
from api.routes import oauth_common as common
from core.oauth import uris
from core.oauth.models import KIND_PRE_REGISTERED, Client, Resource
from core.oauth.server import SCOPE_READ, SCOPE_WRITE
from models.auth import CurrentUser

router = APIRouter(prefix="/oauth/admin", tags=["MCP sign-in admin"])

_SLUG = r"^[a-z][a-z0-9-]{1,39}$"


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


def _limit(request: Request) -> None:
    if (wait := common.rate_limited(request, "admin")) is not None:
        raise HTTPException(status_code=429, detail={"code": "rate_limited", "message": "Too many requests."},
                            headers={"Retry-After": str(wait)})


class ResourceBody(BaseModel):
    resource: str = Field(..., min_length=8, max_length=uris.MAX_URI)
    display_name: str = Field(..., min_length=1, max_length=100)
    scopes: list[str] = Field(default_factory=lambda: [SCOPE_READ, SCOPE_WRITE], min_length=1, max_length=2)
    service_account_id: Optional[UUID] = None
    enabled: bool = True

    @field_validator("resource")
    @classmethod
    def _check_resource(cls, value: str) -> str:
        if not uris.is_valid_resource(value) or "?" in value:
            raise ValueError("must be the server's public http(s) address, without query or fragment")
        return value

    @field_validator("scopes")
    @classmethod
    def _check_scopes(cls, value: list[str]) -> list[str]:
        if not set(value) <= {SCOPE_READ, SCOPE_WRITE}:  # D5
            raise ValueError("scopes are read and write")
        return sorted(set(value))


class ClientBody(BaseModel):
    client_name: str = Field(..., min_length=1, max_length=200)
    redirect_uris: list[str] = Field(..., min_length=1, max_length=20)
    client_uri: Optional[str] = Field(None, max_length=uris.MAX_URI)

    @field_validator("redirect_uris")
    @classmethod
    def _check_redirects(cls, value: list[str]) -> list[str]:
        if not all(uris.is_acceptable_redirect_uri(u) for u in value):
            raise ValueError("each must be https, or http on loopback, without a fragment")
        return value

    @field_validator("client_uri")
    @classmethod
    def _check_client_uri(cls, value: Optional[str]) -> Optional[str]:
        if value is not None and not value.startswith("https://"):
            raise ValueError("must be an https address")
        return value


def _resource_view(r: Resource) -> dict:
    return {"id": r.id, "slug": r.slug, "resource": r.resource, "display_name": r.display_name,
            "scopes": list(r.scopes), "service_account_id": r.service_account_id, "enabled": r.enabled}


def _client_view(c: Client) -> dict:
    return {"id": c.id, "client_id": c.client_id, "kind": c.kind, "client_name": c.client_name,
            "client_uri": c.client_uri, "redirect_uris": list(c.redirect_uris), "blocked": c.blocked,
            "created_at": c.created_at.isoformat() if c.created_at else None,
            "last_used_at": c.last_used_at.isoformat() if c.last_used_at else None}


@router.get("/resources")
async def list_resources(request: Request, _: CurrentUser = Depends(require_super_admin)) -> dict:
    _limit(request)
    return {"resources": [_resource_view(r) for r in await asyncio.to_thread(common.get_repo().list_resources)]}


@router.put("/resources/{slug}")
async def save_resource(slug: str, body: ResourceBody, request: Request,
                        admin: CurrentUser = Depends(require_super_admin)) -> dict:
    """Create or update the MCP server with this slug."""
    import re

    import psycopg2

    _limit(request)
    if not re.match(_SLUG, slug):
        raise _error(422, "invalid_slug", "The slug is 2-40 lowercase letters, digits or hyphens.")
    try:
        saved = await asyncio.to_thread(lambda: common.get_repo().save_resource(
            slug=slug, resource=body.resource, display_name=body.display_name, scopes=body.scopes,
            service_account_id=str(body.service_account_id) if body.service_account_id else None,
            enabled=body.enabled, actor_id=str(admin.id)))
    except psycopg2.errors.UniqueViolation:
        raise _error(409, "resource_address_in_use", "Another MCP server already has this address.") from None
    except psycopg2.errors.ForeignKeyViolation:
        raise _error(422, "unknown_service_account", "That service account does not exist.") from None
    return _resource_view(saved)


@router.get("/clients")
async def list_clients(request: Request, _: CurrentUser = Depends(require_super_admin)) -> dict:
    _limit(request)
    return {"clients": [_client_view(c) for c in await asyncio.to_thread(common.get_repo().list_clients)]}


@router.post("/clients", status_code=201)
async def create_client(body: ClientBody, request: Request,
                        admin: CurrentUser = Depends(require_super_admin)) -> dict:
    """Pre-register a client. It is public (PKCE, no secret); give its
    ``client_id`` to the application."""
    _limit(request)
    created = await asyncio.to_thread(lambda: common.get_repo().create_registered_client(
        kind=KIND_PRE_REGISTERED, client_name=body.client_name, redirect_uris=body.redirect_uris,
        client_uri=body.client_uri, created_by=str(admin.id), **common.caller_of(request).meta))
    return _client_view(created)

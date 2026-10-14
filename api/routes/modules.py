"""Module registry routes.

Components register themselves here at startup (or an operator does it via
the API) instead of requiring a code change to the auth system. See
docs/specs/user-service-foundations.md (Workstream A).
"""

import logging
from typing import Optional

import psycopg2
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator

from api.middleware.permissions import require_auth, require_super_admin
from core.module_registry import (
    DEFAULT_ACTIONS,
    ModuleDef,
    ProtectedModuleError,
    get_module_registry,
    validate_actions,
)
from models.auth import MODULE_KEY_PATTERN, CurrentUser

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/modules", tags=["Module Registry"])


class ModuleInfo(BaseModel):
    """A registered module."""

    key: str
    display_name: str
    description: Optional[str] = None
    actions: list[str]
    is_protected: bool


class ModuleRegistration(BaseModel):
    """Request body for registering a module.

    is_protected is accepted but ignored: only seed migrations may mark a
    module protected.
    """

    key: str = Field(..., pattern=MODULE_KEY_PATTERN)
    display_name: str = Field(..., min_length=2, max_length=100)
    description: Optional[str] = Field(None, max_length=500)
    actions: list[str] = Field(default=list(DEFAULT_ACTIONS))
    is_protected: bool = False

    @field_validator("actions")
    @classmethod
    def _validate_actions(cls, actions: list[str]) -> list[str]:
        # Same rules as ModuleDef (ADR 0001 §2): non-empty, unique, each
        # name matches the action grammar and is not a bundle name.
        return list(validate_actions(actions))


class ModuleListResponse(BaseModel):
    """Module list response."""

    modules: list[ModuleInfo]
    total: int


def _to_info(module: ModuleDef) -> ModuleInfo:
    return ModuleInfo(
        key=module.key,
        display_name=module.display_name,
        description=module.description,
        actions=list(module.actions),
        is_protected=module.is_protected,
    )


@router.get("", response_model=ModuleListResponse)
def list_modules(
    user: CurrentUser = Depends(require_auth),
) -> ModuleListResponse:
    """List all registered modules.

    Any authenticated principal may read the registry — the UI needs it to
    render navigation and the permission matrix.
    """
    modules = get_module_registry().list_modules()
    return ModuleListResponse(
        modules=[_to_info(m) for m in modules],
        total=len(modules),
    )


@router.post("", response_model=ModuleInfo, status_code=201)
def register_module(
    registration: ModuleRegistration,
    user: CurrentUser = Depends(require_super_admin),
) -> ModuleInfo:
    """Register (or update) a module in the GBAC permission system.

    Super admin only. Protected (seed) modules cannot be overwritten.
    """
    registry = get_module_registry()

    try:
        registered = registry.register(
            ModuleDef(
                key=registration.key,
                display_name=registration.display_name,
                description=registration.description,
                actions=tuple(registration.actions),
                is_protected=False,  # Runtime registrations are never protected
            )
        )
    except ProtectedModuleError:
        # Enforced by the upsert itself (WHERE NOT modules.is_protected), so
        # a stale registry cache cannot bypass it.
        raise HTTPException(
            status_code=409,
            detail=f"Module '{registration.key}' is protected and cannot be modified",
        )
    except RuntimeError as e:
        # Registry has no database backing (auth DB not configured)
        logger.error(f"Module registration failed: {e}")
        raise HTTPException(status_code=503, detail="Module registry unavailable")
    except psycopg2.Error as e:
        # The read path serves the seed fallback while the DB is down, so an
        # outage first surfaces here on the write.
        logger.error(f"Module registration failed, database unavailable: {e}")
        raise HTTPException(status_code=503, detail="Module registry unavailable")

    logger.info(f"Module registered: {registered.key} (by {user.email})")
    return _to_info(registered)

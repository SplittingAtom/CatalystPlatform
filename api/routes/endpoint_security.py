"""API routes for endpoint security policy management."""

import logging
from functools import lru_cache
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from api.middleware.permissions import require_super_admin
from config.settings import get_app_db_uri
from core.endpoint_security_repository import EndpointSecurityRepository
from models.auth import CurrentUser
from models.endpoint_security import (
    ALL_MODULES,
    BulkPolicyUpdate,
    BulkUpdateResponse,
    EndpointPolicy,
    EndpointPolicyAuditListResponse,
    EndpointPolicyListResponse,
    EndpointPolicyUpdate,
    PROTECTED_MODULES,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/endpoint-security", tags=["Endpoint Security"])


@lru_cache(maxsize=1)
def get_repository() -> EndpointSecurityRepository:
    """Get or create the endpoint security repository (singleton per worker)."""
    conn_string = get_app_db_uri()
    if not conn_string:
        raise HTTPException(
            status_code=503,
            detail="Application database not configured",
        )
    return EndpointSecurityRepository(conn_string)


@router.get("/policies", response_model=EndpointPolicyListResponse)
def list_policies(
    user: CurrentUser = Depends(require_super_admin),
) -> EndpointPolicyListResponse:
    """
    List all endpoint security policies.

    Requires super admin access.
    """
    repo = get_repository()
    policies = repo.get_all_policies()
    return EndpointPolicyListResponse(policies=policies, total=len(policies))


@router.get("/policies/{module}", response_model=EndpointPolicy)
def get_policy(
    module: str,
    user: CurrentUser = Depends(require_super_admin),
) -> EndpointPolicy:
    """
    Get endpoint security policy for a specific module.

    Requires super admin access.
    """
    # Validate module name
    if module not in ALL_MODULES:
        raise HTTPException(status_code=400, detail=f"Unknown module: {module}")

    repo = get_repository()
    policy = repo.get_policy(module)
    if not policy:
        raise HTTPException(status_code=404, detail=f"Policy not found for module: {module}")
    return policy


@router.put("/policies/{module}", response_model=EndpointPolicy)
def update_policy(
    module: str,
    update: EndpointPolicyUpdate,
    request: Request,
    user: CurrentUser = Depends(require_super_admin),
) -> EndpointPolicy:
    """
    Update endpoint security policy for a module.

    Requires super admin access.

    Note: Modules 'configurations' and 'user_management' are protected
    and cannot be set to 'no_auth'.
    """
    # Validate module name
    if module not in ALL_MODULES:
        raise HTTPException(status_code=400, detail=f"Unknown module: {module}")

    repo = get_repository()

    # Get client IP
    ip_address = request.client.host if request.client else None

    try:
        policy = repo.update_policy(
            module=module,
            auth_mode=update.auth_mode,
            updated_by=user.email,
            ip_address=ip_address,
            reason=update.reason,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    if not policy:
        raise HTTPException(status_code=404, detail=f"Policy not found for module: {module}")

    return policy


@router.post("/bulk-update", response_model=BulkUpdateResponse)
def bulk_update_policies(
    bulk_update: BulkPolicyUpdate,
    request: Request,
    user: CurrentUser = Depends(require_super_admin),
) -> BulkUpdateResponse:
    """
    Bulk update multiple endpoint security policies.

    Requires super admin access.

    Protected modules will be skipped if attempting to set to 'no_auth'.
    """
    repo = get_repository()

    # Get client IP
    ip_address = request.client.host if request.client else None

    # Convert the updates list
    updates = [(module, auth_mode) for module, auth_mode in bulk_update.updates]

    updated_count, skipped_modules = repo.bulk_update(
        updates=updates,
        updated_by=user.email,
        ip_address=ip_address,
        reason=bulk_update.reason,
    )

    message = f"Updated {updated_count} policies"
    if skipped_modules:
        message += f", skipped {len(skipped_modules)} (protected or invalid)"

    return BulkUpdateResponse(
        success=True,
        updated_count=updated_count,
        skipped_modules=skipped_modules,
        message=message,
    )


@router.get("/audit", response_model=EndpointPolicyAuditListResponse)
def get_audit_log(
    module: Optional[str] = Query(None, description="Filter by module"),
    limit: int = Query(50, ge=1, le=100, description="Maximum entries to return"),
    offset: int = Query(0, ge=0, description="Offset for pagination"),
    user: CurrentUser = Depends(require_super_admin),
) -> EndpointPolicyAuditListResponse:
    """
    Get endpoint security policy audit log.

    Requires super admin access.
    """
    repo = get_repository()
    items, total = repo.get_audit_log(module=module, limit=limit, offset=offset)

    return EndpointPolicyAuditListResponse(
        items=items,
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/protected-modules")
def get_protected_modules(
    user: CurrentUser = Depends(require_super_admin),
) -> dict:
    """
    Get the list of protected modules that cannot be set to no_auth.

    Requires super admin access.
    """
    return {
        "protected_modules": list(PROTECTED_MODULES),
        "description": "These modules cannot be set to 'no_auth' for security reasons",
    }

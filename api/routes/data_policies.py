"""Data Policies admin API routes.

Proxies requests to the Shield microservice for policy management.
Read endpoints require shield:reader access, write endpoints require shield:contributor.
"""

import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from api.middleware.permissions import require_access
from config.settings import is_feature_enabled
from core.data_policies.client import get_shield_client
from core.data_policies.models import DataPolicy, PolicyCreate, PolicyUpdate
from core.data_policies.schema_validation import (
    PolicyColumnError,
    find_stale_policies,
    validate_policy_columns,
)
from models.auth import AccessLevel, CurrentUser

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/data-policies", tags=["Data Policies"])


def _get_auth_token(request: Request) -> Optional[str]:
    """Extract the auth token from the request."""
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        return auth_header[7:]
    return None


def _check_feature_enabled() -> None:
    """Ensure the data_policies feature flag is enabled."""
    if not is_feature_enabled("data_policies"):
        raise HTTPException(
            status_code=404,
            detail="Data policies feature is not enabled. "
            "Enable the 'data_policies' feature flag to use this endpoint.",
        )


def _schema_access():
    """(all table identifiers, schema lookup) from the live Iceberg catalog."""
    from api.routes.data import get_catalog

    catalog = get_catalog()
    return (
        catalog.list_all_tables(),
        lambda ident: [f["name"] for f in catalog.get_table_schema(ident)],
    )


def _ensure_columns_exist(
    policy_type: str,
    catalog_pattern: str,
    namespace_pattern: str,
    table_pattern: str,
    masking_columns: list[str],
    filter_expression: Optional[str],
) -> None:
    """400 if the policy names columns missing from a table it matches (CAT-95)."""
    if policy_type not in ("masking", "row_filter"):
        return
    try:
        tables, schema_of = _schema_access()
    except Exception as e:
        logger.error(f"Cannot load catalog schemas to validate policy: {e}")
        raise HTTPException(
            status_code=503,
            detail="Cannot validate policy columns: catalog unavailable. Try again shortly.",
        )
    try:
        validate_policy_columns(
            policy_type, catalog_pattern, namespace_pattern, table_pattern,
            masking_columns, filter_expression, tables, schema_of,
        )
    except PolicyColumnError as e:
        raise HTTPException(status_code=400, detail=str(e))


_COLUMN_FIELDS = (
    "catalog_pattern", "namespace_pattern", "table_pattern",
    "masking_columns", "filter_expression", "is_enabled",
)


def _merged_policy(existing: DataPolicy, update: PolicyUpdate) -> DataPolicy:
    """The policy as it would look after ``update`` (never mutates ``existing``)."""
    changes = update.model_dump(exclude_unset=True, include=set(_COLUMN_FIELDS))
    return existing.model_copy(update=changes)


# ============================================================================
# Policy List + Create (no path params — must come before /{policy_id})
# ============================================================================


@router.get("")
def list_policies(
    request: Request,
    user: CurrentUser = Depends(require_access("shield", AccessLevel.READER)),
):
    """List all data policies."""
    _check_feature_enabled()

    try:
        client = get_shield_client()
        token = _get_auth_token(request)
        policies = client.list_policies(auth_token=token)
        return {"policies": [p.model_dump() for p in policies], "total": len(policies)}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to list policies: {e}")
        raise HTTPException(status_code=502, detail=f"Shield service error: {e}")


@router.post("", status_code=201)
def create_policy(
    policy: PolicyCreate,
    request: Request,
    user: CurrentUser = Depends(require_access("shield", AccessLevel.CONTRIBUTOR)),
):
    """Create a new data policy."""
    _check_feature_enabled()

    if policy.is_enabled:
        _ensure_columns_exist(
            policy.policy_type, policy.catalog_pattern, policy.namespace_pattern,
            policy.table_pattern, policy.masking_columns, policy.filter_expression,
        )

    try:
        client = get_shield_client()
        token = _get_auth_token(request)
        created = client.create_policy(policy, auth_token=token)
        return created.model_dump()
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to create policy: {e}")
        raise HTTPException(status_code=502, detail=f"Shield service error: {e}")


# ============================================================================
# Audit Log + Cache (fixed paths — must come before /{policy_id})
# ============================================================================


@router.get("/audit")
def get_audit_log(
    request: Request,
    user_id: Optional[str] = Query(default=None),
    table_identifier: Optional[str] = Query(default=None, alias="table"),
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    user: CurrentUser = Depends(require_access("shield", AccessLevel.READER)),
):
    """Query the policy audit log."""
    _check_feature_enabled()

    try:
        client = get_shield_client()
        token = _get_auth_token(request)
        result = client.get_audit_log(
            user_id=user_id,
            table_identifier=table_identifier,
            limit=limit,
            offset=offset,
            auth_token=token,
        )
        return result.model_dump()
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get audit log: {e}")
        raise HTTPException(status_code=502, detail=f"Shield service error: {e}")


@router.get("/health")
def policy_schema_health(
    request: Request,
    user: CurrentUser = Depends(require_access("shield", AccessLevel.READER)),
):
    """Read-only: enabled policies whose column references no longer match the schema.

    A stale policy makes every non-admin (keyed) query on its tables fail with
    POLICY_ERROR, while admin queries bypass policies and keep working.
    """
    _check_feature_enabled()

    try:
        client = get_shield_client()
        policies = client.list_policies(auth_token=_get_auth_token(request))
        tables, schema_of = _schema_access()
        stale = find_stale_policies(
            [p.model_dump() for p in policies], tables, schema_of
        )
        return {
            "healthy": not stale,
            "policies_checked": len(policies),
            "stale_policies": stale,
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed policy schema health check: {e}")
        raise HTTPException(status_code=502, detail=f"Policy health check failed: {e}")


@router.post("/cache/invalidate", status_code=204)
def invalidate_cache(
    request: Request,
    user: CurrentUser = Depends(require_access("shield", AccessLevel.CONTRIBUTOR)),
):
    """Clear the Shield policy evaluation cache."""
    _check_feature_enabled()

    try:
        client = get_shield_client()
        token = _get_auth_token(request)
        client.invalidate_cache(auth_token=token)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to invalidate cache: {e}")
        raise HTTPException(status_code=502, detail=f"Shield service error: {e}")


# ============================================================================
# Policy CRUD by ID (path param routes — must come after fixed paths)
# ============================================================================


@router.get("/{policy_id}")
def get_policy(
    policy_id: str,
    request: Request,
    user: CurrentUser = Depends(require_access("shield", AccessLevel.READER)),
):
    """Get a policy by ID."""
    _check_feature_enabled()

    try:
        client = get_shield_client()
        token = _get_auth_token(request)
        policy = client.get_policy(policy_id, auth_token=token)
        return policy.model_dump()
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get policy {policy_id}: {e}")
        raise HTTPException(status_code=502, detail=f"Shield service error: {e}")


@router.put("/{policy_id}")
def update_policy(
    policy_id: str,
    update: PolicyUpdate,
    request: Request,
    user: CurrentUser = Depends(require_access("shield", AccessLevel.CONTRIBUTOR)),
):
    """Update an existing data policy."""
    _check_feature_enabled()

    try:
        client = get_shield_client()
        token = _get_auth_token(request)
        if update.model_fields_set & set(_COLUMN_FIELDS):
            merged = _merged_policy(client.get_policy(policy_id, auth_token=token), update)
            if merged.is_enabled:
                _ensure_columns_exist(
                    merged.policy_type, merged.catalog_pattern, merged.namespace_pattern,
                    merged.table_pattern, merged.masking_columns, merged.filter_expression,
                )
        updated = client.update_policy(policy_id, update, auth_token=token)
        return updated.model_dump()
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to update policy {policy_id}: {e}")
        raise HTTPException(status_code=502, detail=f"Shield service error: {e}")


@router.delete("/{policy_id}", status_code=204)
def delete_policy(
    policy_id: str,
    request: Request,
    user: CurrentUser = Depends(require_access("shield", AccessLevel.CONTRIBUTOR)),
):
    """Delete a data policy."""
    _check_feature_enabled()

    try:
        client = get_shield_client()
        token = _get_auth_token(request)
        client.delete_policy(policy_id, auth_token=token)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to delete policy {policy_id}: {e}")
        raise HTTPException(status_code=502, detail=f"Shield service error: {e}")

"""Personal API key management routes for Catalyst AI Datalake."""

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request

from api.middleware.auth import get_current_user
from config.settings import get_app_db_uri, is_auth_enabled
from core.user_api_keys_repository import UserApiKeysRepository
from models.auth import (
    CurrentUser,
    MAX_PERSONAL_KEYS_PER_USER,
    PERSONAL_KEY_MAX_EXPIRATION_DAYS,
    UserApiKey,
    UserApiKeyCreate,
    UserApiKeyListResponse,
    UserApiKeyWithKey,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api-keys", tags=["Personal API Keys"])


def _get_repository() -> UserApiKeysRepository:
    """Get the user API keys repository."""
    conn_string = get_app_db_uri()
    if not conn_string:
        raise HTTPException(
            status_code=500,
            detail="Application database not configured",
        )
    return UserApiKeysRepository(conn_string)


def _get_request_info(request: Request) -> tuple[str | None, str | None]:
    """Extract IP address and user agent from request."""
    ip_address = request.client.host if request.client else None
    user_agent = request.headers.get("User-Agent")
    return ip_address, user_agent


@router.get("", response_model=UserApiKeyListResponse)
async def list_my_keys(
    user: CurrentUser = Depends(get_current_user),
) -> UserApiKeyListResponse:
    """
    List all personal API keys for the current user.

    Returns all keys (active and inactive) with metadata.
    The actual key values are not returned.
    """
    if not is_auth_enabled():
        raise HTTPException(
            status_code=400,
            detail="Authentication is not enabled",
        )

    if user.is_service_account:
        raise HTTPException(
            status_code=403,
            detail="Service accounts cannot manage personal API keys",
        )

    repo = _get_repository()
    keys = repo.get_user_keys(user.id)

    return UserApiKeyListResponse(
        keys=keys,
        total=len(keys),
        max_allowed=MAX_PERSONAL_KEYS_PER_USER,
    )


@router.post("", response_model=UserApiKeyWithKey, status_code=201)
async def create_key(
    request: Request,
    data: UserApiKeyCreate,
    user: CurrentUser = Depends(get_current_user),
) -> UserApiKeyWithKey:
    """
    Create a new personal API key.

    **Important Security Notes:**
    - The full API key is only returned ONCE in this response
    - Store it securely; it cannot be retrieved again
    - Maximum {max_keys} active keys allowed per user
    - Expiration is 1-{max_days} days, or `expires_in_days: null` for a key that never expires

    Personal API keys:
    - Use the prefix `pk_live_` (vs `sk_live_` for service accounts)
    - Never have super admin privileges
    - Cannot access user_management module
    - Are revoked on password change
    """.format(
        max_keys=MAX_PERSONAL_KEYS_PER_USER,
        max_days=PERSONAL_KEY_MAX_EXPIRATION_DAYS,
    )
    if not is_auth_enabled():
        raise HTTPException(
            status_code=400,
            detail="Authentication is not enabled",
        )

    if user.is_service_account:
        raise HTTPException(
            status_code=403,
            detail="Service accounts cannot manage personal API keys",
        )

    repo = _get_repository()
    ip_address, user_agent = _get_request_info(request)

    try:
        key = repo.create_key(
            user_id=user.id,
            data=data,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return key
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Failed to create API key: {e}")
        # Check for PostgreSQL constraint violation
        if "Maximum" in str(e) and "active API keys" in str(e):
            raise HTTPException(
                status_code=400,
                detail=f"Maximum {MAX_PERSONAL_KEYS_PER_USER} active API keys allowed",
            )
        if "unique_user_key_name" in str(e):
            raise HTTPException(
                status_code=400,
                detail=f"A key with name '{data.name}' already exists",
            )
        raise HTTPException(
            status_code=500,
            detail="Failed to create API key",
        )


@router.get("/{key_id}", response_model=UserApiKey)
async def get_key(
    key_id: UUID,
    user: CurrentUser = Depends(get_current_user),
) -> UserApiKey:
    """
    Get details of a specific personal API key.

    Note: The actual key value is not returned.
    """
    if not is_auth_enabled():
        raise HTTPException(
            status_code=400,
            detail="Authentication is not enabled",
        )

    if user.is_service_account:
        raise HTTPException(
            status_code=403,
            detail="Service accounts cannot manage personal API keys",
        )

    repo = _get_repository()
    key = repo.get_key(key_id, user.id)

    if not key:
        raise HTTPException(status_code=404, detail="API key not found")

    return key


@router.post("/{key_id}/rotate", response_model=UserApiKeyWithKey)
async def rotate_key(
    request: Request,
    key_id: UUID,
    user: CurrentUser = Depends(get_current_user),
) -> UserApiKeyWithKey:
    """
    Rotate an existing API key.

    Generates a new key secret while keeping the same key ID and metadata.
    The old key immediately becomes invalid.

    **Important**: The new key is only returned ONCE in this response.
    """
    if not is_auth_enabled():
        raise HTTPException(
            status_code=400,
            detail="Authentication is not enabled",
        )

    if user.is_service_account:
        raise HTTPException(
            status_code=403,
            detail="Service accounts cannot manage personal API keys",
        )

    repo = _get_repository()
    ip_address, user_agent = _get_request_info(request)

    try:
        key = repo.rotate_key(
            key_id=key_id,
            user_id=user.id,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        if not key:
            raise HTTPException(status_code=404, detail="API key not found")
        return key
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to rotate API key: {e}")
        raise HTTPException(
            status_code=500,
            detail="Failed to rotate API key",
        )


@router.delete("/{key_id}", status_code=204)
async def revoke_key(
    request: Request,
    key_id: UUID,
    user: CurrentUser = Depends(get_current_user),
) -> None:
    """
    Revoke (delete) a personal API key.

    The key is soft-deleted and can no longer be used for authentication.
    This action cannot be undone.
    """
    if not is_auth_enabled():
        raise HTTPException(
            status_code=400,
            detail="Authentication is not enabled",
        )

    if user.is_service_account:
        raise HTTPException(
            status_code=403,
            detail="Service accounts cannot manage personal API keys",
        )

    repo = _get_repository()
    ip_address, user_agent = _get_request_info(request)

    success = repo.revoke_key(
        key_id=key_id,
        user_id=user.id,
        ip_address=ip_address,
        user_agent=user_agent,
    )

    if not success:
        raise HTTPException(status_code=404, detail="API key not found")

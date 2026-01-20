"""Authentication routes for Catalyst Data Platform."""

import logging
from typing import Optional
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, EmailStr

from api.middleware.auth import get_current_user, get_optional_user
from config.settings import get_settings, is_auth_enabled
from core.supabase_client import get_supabase_client
from models.auth import AuthStatus, CurrentUser, PermissionMatrix

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["Authentication"])


class SyncUserRequest(BaseModel):
    """Request to sync a user from Supabase."""

    email: EmailStr
    display_name: Optional[str] = None


class SyncUserResponse(BaseModel):
    """Response from user sync."""

    id: UUID
    email: str
    display_name: Optional[str]
    is_new_user: bool
    is_super_admin: bool


class LoginRequest(BaseModel):
    """Login request with email and password."""

    email: EmailStr
    password: str


class RefreshRequest(BaseModel):
    """Refresh token request."""

    refresh_token: str


@router.get("/status", response_model=AuthStatus)
async def get_auth_status():
    """
    Check authentication status.

    Returns whether auth is enabled and the Supabase URL if enabled.
    This endpoint is always public.
    """
    settings = get_settings()

    if not is_auth_enabled():
        return AuthStatus(enabled=False)

    return AuthStatus(
        enabled=True,
        supabase_url=settings.auth.supabase_url,
    )


@router.post("/login")
async def login(request: LoginRequest):
    """
    Proxy login request to Supabase GoTrue.

    This endpoint handles the authentication with GoTrue server-side,
    avoiding CORS issues when GoTrue is accessed directly from the browser.
    """
    if not is_auth_enabled():
        raise HTTPException(status_code=400, detail="Authentication is not enabled")

    settings = get_settings()
    gotrue_url = settings.auth.supabase_url

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.post(
                f"{gotrue_url}/token?grant_type=password",
                json={
                    "email": request.email,
                    "password": request.password,
                },
                headers={
                    "Content-Type": "application/json",
                    "apikey": settings.auth.supabase_anon_key,
                },
            )

            # Return the response from GoTrue
            return JSONResponse(
                status_code=response.status_code,
                content=response.json(),
            )
    except httpx.RequestError as e:
        logger.error(f"Failed to connect to GoTrue: {e}")
        raise HTTPException(
            status_code=503,
            detail="Authentication service unavailable",
        )


@router.post("/refresh")
async def refresh_token(request: RefreshRequest):
    """
    Proxy refresh token request to Supabase GoTrue.

    This endpoint refreshes an access token using a refresh token.
    """
    if not is_auth_enabled():
        raise HTTPException(status_code=400, detail="Authentication is not enabled")

    settings = get_settings()
    gotrue_url = settings.auth.supabase_url

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.post(
                f"{gotrue_url}/token?grant_type=refresh_token",
                json={
                    "refresh_token": request.refresh_token,
                },
                headers={
                    "Content-Type": "application/json",
                    "apikey": settings.auth.supabase_anon_key,
                },
            )

            return JSONResponse(
                status_code=response.status_code,
                content=response.json(),
            )
    except httpx.RequestError as e:
        logger.error(f"Failed to connect to GoTrue: {e}")
        raise HTTPException(
            status_code=503,
            detail="Authentication service unavailable",
        )


@router.get("/user")
async def get_user_from_token(request: Request):
    """
    Get user info from access token via GoTrue.

    Validates the token with GoTrue and returns user info.
    """
    if not is_auth_enabled():
        raise HTTPException(status_code=400, detail="Authentication is not enabled")

    auth_header = request.headers.get("Authorization")
    if not auth_header or not auth_header.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing or invalid authorization header")

    token = auth_header.replace("Bearer ", "")
    settings = get_settings()
    gotrue_url = settings.auth.supabase_url

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.get(
                f"{gotrue_url}/user",
                headers={
                    "Authorization": f"Bearer {token}",
                    "apikey": settings.auth.supabase_anon_key,
                },
            )

            return JSONResponse(
                status_code=response.status_code,
                content=response.json(),
            )
    except httpx.RequestError as e:
        logger.error(f"Failed to connect to GoTrue: {e}")
        raise HTTPException(
            status_code=503,
            detail="Authentication service unavailable",
        )


@router.get("/me", response_model=CurrentUser)
async def get_current_user_info(
    request: Request,
    user: CurrentUser = Depends(get_current_user),
):
    """
    Get current authenticated user with permissions.

    Returns the full user object including:
    - User info (id, email, display name)
    - Role with permissions
    - Groups with permissions
    - Effective permission matrix
    """
    return user


@router.get("/permissions", response_model=PermissionMatrix)
async def get_my_permissions(
    user: CurrentUser = Depends(get_current_user),
):
    """
    Get current user's effective permissions.

    Returns a matrix of module -> access level.
    """
    return user.effective_permissions


@router.post("/sync", response_model=SyncUserResponse)
async def sync_user(
    request: Request,
    user: CurrentUser = Depends(get_current_user),
):
    """
    Sync current user from Supabase to application database.

    This is called after Supabase login to ensure the user exists
    in the application database with proper role/permissions.

    The first user to sync becomes a super admin.
    """
    if not is_auth_enabled():
        raise HTTPException(
            status_code=400,
            detail="Authentication is not enabled",
        )

    # The middleware already synced the user, just return their info
    settings = get_settings()
    if settings.catalog.db_backend != "postgresql":
        raise HTTPException(
            status_code=500,
            detail="User sync requires PostgreSQL backend",
        )

    from core.auth_repository import AuthRepository

    conn_string = (
        f"postgresql://{settings.catalog.pg_user}:{settings.catalog.pg_password}"
        f"@{settings.catalog.pg_host}:{settings.catalog.pg_port}/{settings.catalog.pg_database}"
    )
    auth_repo = AuthRepository(conn_string)

    # Get fresh user data
    db_user = auth_repo.get_user(user.id)
    if not db_user:
        raise HTTPException(status_code=404, detail="User not found")

    return SyncUserResponse(
        id=db_user.id,
        email=db_user.email,
        display_name=db_user.display_name,
        is_new_user=False,  # Already synced by middleware
        is_super_admin=db_user.is_super_admin,
    )


@router.get("/supabase/health")
async def check_supabase_health():
    """
    Check if Supabase GoTrue is healthy.

    Returns connection status to the Supabase auth server.
    """
    if not is_auth_enabled():
        return {"healthy": False, "reason": "Auth not enabled"}

    supabase = get_supabase_client()
    is_healthy = await supabase.health_check()

    return {
        "healthy": is_healthy,
        "url": supabase.url,
    }


@router.post("/logout")
async def logout(
    request: Request,
    user: Optional[CurrentUser] = Depends(get_optional_user),
):
    """
    Log out the current user.

    Note: Actual token invalidation happens on the client side
    by clearing the Supabase session. This endpoint is for
    audit logging purposes.
    """
    if user and user.id != UUID("00000000-0000-0000-0000-000000000000"):
        # Log the logout event
        settings = get_settings()
        if settings.catalog.db_backend == "postgresql":
            try:
                from core.auth_repository import AuthRepository
                from models.auth import AuditEventType

                conn_string = (
                    f"postgresql://{settings.catalog.pg_user}:{settings.catalog.pg_password}"
                    f"@{settings.catalog.pg_host}:{settings.catalog.pg_port}/{settings.catalog.pg_database}"
                )
                auth_repo = AuthRepository(conn_string)

                ip_address = request.client.host if request.client else None
                user_agent = request.headers.get("User-Agent")

                with auth_repo._get_cursor() as cursor:
                    auth_repo._log_audit(
                        cursor,
                        AuditEventType.LOGOUT,
                        user_id=user.id,
                        ip_address=ip_address,
                        user_agent=user_agent,
                    )
            except Exception as e:
                logger.warning(f"Failed to log logout event: {e}")

    return {"success": True}

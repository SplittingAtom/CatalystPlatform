"""Permission guards for FastAPI route protection."""

import logging
from functools import wraps
from typing import Callable, Optional

from fastapi import Depends, HTTPException, Request

from config.settings import get_settings, is_auth_enabled
from core.permissions import can_read, can_write, has_access
from models.auth import AccessLevel, CurrentUser, Module

from .auth import get_current_user, get_optional_user

logger = logging.getLogger(__name__)


def require_auth(request: Request) -> CurrentUser:
    """
    Dependency that requires authentication.

    Usage:
        @app.get("/protected")
        def protected(user: CurrentUser = Depends(require_auth)):
            ...
    """
    if not is_auth_enabled():
        from core.permissions import ANONYMOUS_USER
        return ANONYMOUS_USER

    return get_current_user(request)


def require_access(module: Module, level: AccessLevel = AccessLevel.READER):
    """
    Dependency factory that requires a specific access level on a module.

    Usage:
        @app.get("/catalog")
        def catalog(user: CurrentUser = Depends(require_access(Module.CATALOG, AccessLevel.READER))):
            ...
    """
    def dependency(request: Request) -> CurrentUser:
        if not is_auth_enabled():
            from core.permissions import ANONYMOUS_USER
            return ANONYMOUS_USER

        user = get_current_user(request)

        if not has_access(user, module, level):
            # Log permission denied
            _log_permission_denied(user, module, level, request)

            raise HTTPException(
                status_code=403,
                detail=f"Access denied: requires {level.value} access to {module.value}",
            )

        return user

    return dependency


def require_reader(module: Module):
    """Shorthand for require_access(module, AccessLevel.READER)."""
    return require_access(module, AccessLevel.READER)


def require_contributor(module: Module):
    """Shorthand for require_access(module, AccessLevel.CONTRIBUTOR)."""
    return require_access(module, AccessLevel.CONTRIBUTOR)


def require_catalog_reader(request: Request) -> CurrentUser:
    """Requires reader access to catalog module."""
    return require_access(Module.CATALOG, AccessLevel.READER)(request)


def require_catalog_contributor(request: Request) -> CurrentUser:
    """Requires contributor access to catalog module."""
    return require_access(Module.CATALOG, AccessLevel.CONTRIBUTOR)(request)


def require_ingestion_contributor(request: Request) -> CurrentUser:
    """Requires contributor access to ingestion module."""
    return require_access(Module.INGESTION, AccessLevel.CONTRIBUTOR)(request)


def require_wrangling_reader(request: Request) -> CurrentUser:
    """Requires reader access to wrangling module."""
    return require_access(Module.WRANGLING, AccessLevel.READER)(request)


def require_wrangling_contributor(request: Request) -> CurrentUser:
    """Requires contributor access to wrangling module."""
    return require_access(Module.WRANGLING, AccessLevel.CONTRIBUTOR)(request)


def require_query_reader(request: Request) -> CurrentUser:
    """Requires reader access to query module."""
    return require_access(Module.QUERY, AccessLevel.READER)(request)


def require_query_contributor(request: Request) -> CurrentUser:
    """Requires contributor access to query module."""
    return require_access(Module.QUERY, AccessLevel.CONTRIBUTOR)(request)


def require_bi_reader(request: Request) -> CurrentUser:
    """Requires reader access to BI module."""
    return require_access(Module.BI, AccessLevel.READER)(request)


def require_bi_contributor(request: Request) -> CurrentUser:
    """Requires contributor access to BI module."""
    return require_access(Module.BI, AccessLevel.CONTRIBUTOR)(request)


def require_notebook_reader(request: Request) -> CurrentUser:
    """Requires reader access to notebook module."""
    return require_access(Module.NOTEBOOK, AccessLevel.READER)(request)


def require_notebook_contributor(request: Request) -> CurrentUser:
    """Requires contributor access to notebook module."""
    return require_access(Module.NOTEBOOK, AccessLevel.CONTRIBUTOR)(request)


def require_logs_reader(request: Request) -> CurrentUser:
    """Requires reader access to logs module."""
    return require_access(Module.LOGS, AccessLevel.READER)(request)


def require_config_contributor(request: Request) -> CurrentUser:
    """Requires contributor access to configurations module."""
    return require_access(Module.CONFIGURATIONS, AccessLevel.CONTRIBUTOR)(request)


def require_user_management(request: Request) -> CurrentUser:
    """Requires contributor access to user management module."""
    return require_access(Module.USER_MANAGEMENT, AccessLevel.CONTRIBUTOR)(request)


def require_super_admin(request: Request) -> CurrentUser:
    """
    Dependency that requires super admin access.

    Usage:
        @app.get("/admin")
        def admin(user: CurrentUser = Depends(require_super_admin)):
            ...
    """
    if not is_auth_enabled():
        from core.permissions import ANONYMOUS_USER
        return ANONYMOUS_USER

    user = get_current_user(request)

    if not user.is_super_admin:
        raise HTTPException(
            status_code=403,
            detail="Access denied: requires super admin privileges",
        )

    return user


def _log_permission_denied(
    user: CurrentUser,
    module: Module,
    required: AccessLevel,
    request: Request,
) -> None:
    """Log a permission denied event to the audit log."""
    try:
        settings = get_settings()
        if settings.catalog.db_backend == "postgresql":
            from core.auth_repository import AuthRepository

            conn_string = (
                f"postgresql://{settings.catalog.pg_user}:{settings.catalog.pg_password}"
                f"@{settings.catalog.pg_host}:{settings.catalog.pg_port}/{settings.catalog.pg_database}"
            )
            auth_repo = AuthRepository(conn_string)

            # Get client IP
            ip_address = request.client.host if request.client else None

            auth_repo.log_permission_denied(
                user_id=user.id,
                module=module,
                required_access=required,
                ip_address=ip_address,
            )
    except Exception as e:
        logger.warning(f"Failed to log permission denied event: {e}")


def check_access(user: CurrentUser, module: Module, level: AccessLevel) -> bool:
    """
    Check if user has access without raising exception.

    Useful for conditional logic in endpoints.
    """
    if not is_auth_enabled():
        return True
    return has_access(user, module, level)


def get_user_modules(user: CurrentUser, level: AccessLevel = AccessLevel.READER) -> list[Module]:
    """
    Get list of modules the user can access.

    Args:
        user: Current user
        level: Required access level

    Returns:
        List of accessible modules
    """
    if not is_auth_enabled():
        return list(Module)

    from core.permissions import get_accessible_modules
    return get_accessible_modules(user, level)

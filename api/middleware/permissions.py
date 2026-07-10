"""Permission guards for FastAPI route protection."""

import logging
from typing import Iterable, Optional

from fastapi import HTTPException, Request

from config.settings import is_auth_enabled, get_app_db_uri
from core.metrics import AUTH_AUDIT_WRITE_FAILURES
from core.permissions import has_access
from models.auth import AccessLevel, CurrentUser, Module, Permission

from .auth import get_current_user

logger = logging.getLogger(__name__)

# Cached audit repository — rebuilt only if the connection string changes.
_audit_repo = None
_audit_repo_conn_string: str | None = None


def _get_audit_repository(conn_string: str):
    """Return a shared AuthRepository for audit writes."""
    global _audit_repo, _audit_repo_conn_string
    if _audit_repo is None or conn_string != _audit_repo_conn_string:
        from core.auth_repository import AuthRepository

        _audit_repo = AuthRepository(conn_string)
        _audit_repo_conn_string = conn_string
    return _audit_repo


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

    Module keys are plain strings validated against the module registry;
    a guard on an unregistered module logs a warning (once per process)
    and denies everyone except super admins — fail-safe, never fail-open.

    Usage:
        @app.get("/catalog")
        def catalog(user: CurrentUser = Depends(require_access("catalog", AccessLevel.READER))):
            ...
    """
    def dependency(request: Request) -> CurrentUser:
        if not is_auth_enabled():
            from core.permissions import ANONYMOUS_USER
            return ANONYMOUS_USER

        _warn_if_unregistered(module)

        user = get_current_user(request)

        if not has_access(user, module, level):
            # Log permission denied
            _log_permission_denied(user, module, level, request)

            raise HTTPException(
                status_code=403,
                detail=f"Access denied: requires {level.value} access to {module}",
            )

        return user

    return dependency


def require_reader(module: Module):
    """Shorthand for require_access(module, AccessLevel.READER)."""
    return require_access(module, AccessLevel.READER)


def require_contributor(module: Module):
    """Shorthand for require_access(module, AccessLevel.CONTRIBUTOR)."""
    return require_access(module, AccessLevel.CONTRIBUTOR)


_unregistered_warned: set[str] = set()


def _warn_if_unregistered(module: Module) -> None:
    """Warn (once per module per process) when a guard references a module
    key missing from the registry — usually a typo or a component that
    forgot to register itself. Enforcement lives in
    core.permissions.has_access, which denies unregistered modules for
    non-super-admins; this only makes the misconfiguration visible."""
    if module in _unregistered_warned:
        return
    try:
        from core.module_registry import get_module_registry

        if module not in get_module_registry().module_keys():
            _unregistered_warned.add(module)
            logger.warning(
                f"Route guard references unregistered module {module!r}; "
                "only super admins will have access until it is registered"
            )
    except Exception:
        # Registry unavailable — permission checks still apply.
        pass


def require_registered_modules(permissions: Optional[Iterable[Permission]]) -> None:
    """Reject permission grants naming modules absent from the registry.

    Pydantic validates only the key shape; this is the registry-membership
    check at the API write boundary. Without it an unknown key dies on the
    fk_*_module constraint as an unhandled 500. Call before any repository
    work in role/group/service-account create and update handlers.
    """
    if not permissions:
        return
    from core.module_registry import get_module_registry

    registered = get_module_registry().module_keys()
    unknown = sorted({p.module for p in permissions} - registered)
    if unknown:
        raise HTTPException(
            status_code=422,
            detail=(
                f"Unknown module keys: {', '.join(unknown)}. "
                "Register the module first via POST /modules."
            ),
        )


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
    """Log a permission denied event to the audit log.

    Never raises — the denied request must still receive its 403 — but
    dropped writes are counted in AUTH_AUDIT_WRITE_FAILURES and logged
    as errors so they are visible in monitoring.
    """
    try:
        conn_string = get_app_db_uri()
        if conn_string:
            auth_repo = _get_audit_repository(conn_string)

            # Get client IP
            ip_address = request.client.host if request.client else None

            auth_repo.log_permission_denied(
                user_id=user.id,
                module=module,
                required_access=required,
                ip_address=ip_address,
            )
    except Exception as e:
        AUTH_AUDIT_WRITE_FAILURES.labels(event_type="permission_denied").inc()
        logger.error(f"Dropped permission-denied audit event: {e}")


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
        from core.module_registry import get_module_registry
        return sorted(get_module_registry().module_keys())

    from core.permissions import get_accessible_modules
    return get_accessible_modules(user, level)

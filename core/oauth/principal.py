"""What a sign-in token may do: the person's rights, narrowed (spec 4.2, D5).

Two rules, applied in this order:

1. The rule personal API keys follow: never super admin, never
   ``user_management`` (the caller passes a principal already built that way).
2. Scope. ``write`` carries the person's levels as they are. Without it every
   module is capped at ``reader``, so the token can read what the person can
   read and change nothing.

Pure functions; nothing here looks a token up.
"""

from __future__ import annotations

from typing import Iterable

from models.auth import AccessLevel, CurrentUser, PermissionMatrix

SCOPE_READ, SCOPE_WRITE = "read", "write"
NEVER_GRANTED = ("user_management",)


def may_write(scope: Iterable[str]) -> bool:
    return SCOPE_WRITE in scope


def narrow_to_scope(user: CurrentUser, scope: Iterable[str]) -> CurrentUser:
    """A copy of ``user`` holding no more than ``scope`` allows."""
    scope = tuple(scope)
    grants_anything = SCOPE_READ in scope or SCOPE_WRITE in scope  # write implies read
    levels: dict[str, AccessLevel] = {}
    for module, level in user.effective_permissions.root.items():
        if module in NEVER_GRANTED or level == AccessLevel.NONE or not grants_anything:
            continue
        levels[module] = level if may_write(scope) else AccessLevel.READER
    # CurrentUser is frozen and may be shared: build a new one, never mutate.
    return user.model_copy(update={"is_super_admin": False, "is_service_account": False,
                                   "effective_permissions": PermissionMatrix(levels)})

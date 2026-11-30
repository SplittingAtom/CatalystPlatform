"""Shield policy resolvers bound to a principal, for paths without a request.

The DuckDB query routes build their CAT-216 resolver from ``request.state.user``
(api.routes.query._policy_resolver). Saved-view execution, view schema
inference, Feature Store preview/builds and scheduler SQL jobs need the same
registration-time enforcement for a *known user* — the caller, or the owner of
a job that runs later on the scheduler worker. This module provides that:

* :func:`evaluate_user_policies` — one Shield evaluation for a user (deny
  raises PermissionError).
* :func:`resolver_for_user` — a PolicyResolver for an in-hand user object.
* :func:`resolver_for_owner` — a PolicyResolver for a user id, loaded from the
  App DB at first use (run time), failing closed when the owner is unknown,
  inactive or absent.

Every resolver also carries the principal's identity as ``.viewer`` so the
query engine can restrict which Catalyst views it splices in (L10).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Optional

from core.data_policies.access import access_denial
from core.data_policies.enforcement import PolicyResolver, TablePolicy, policies_from_directives

logger = logging.getLogger(__name__)

NO_OWNER_MESSAGE = (
    "Data policies are enabled but this job has no owner, so its access cannot "
    "be evaluated. Recreate the job while signed in."
)


class PolicyEngineUnavailable(Exception):
    """Shield could not be consulted; the read is blocked (fail closed)."""

    error_code = "POLICY_ERROR"


@dataclass(frozen=True)
class Viewer:
    """Who a query runs as, for Catalyst view visibility (owner/group/public)."""

    user_id: Optional[str]
    group_ids: frozenset[str] = frozenset()

    @classmethod
    def of(cls, user: Any) -> "Viewer":
        groups = frozenset(str(g.id) for g in (getattr(user, "groups", None) or []))
        user_id = getattr(user, "id", None)
        return cls(str(user_id) if user_id is not None else None, groups)


class BoundResolver:
    """A PolicyResolver that also knows its principal (``viewer``)."""

    def __init__(self, resolve: PolicyResolver, viewer: Optional[Viewer]):
        self._resolve = resolve
        self.viewer = viewer

    def __call__(self, tables: frozenset[str]) -> Mapping[str, TablePolicy]:
        return self._resolve(tables)


def viewer_of(resolver: Any) -> Optional[Viewer]:
    """The principal a resolver acts for, or None (unknown caller)."""
    return getattr(resolver, "viewer", None)


def _policies_enabled() -> bool:
    from config.settings import is_feature_enabled

    return is_feature_enabled("data_policies")


def evaluate_user_policies(user: Any, tables: list[str]) -> tuple[list, list]:
    """Evaluate Shield for ``user`` on ``tables``: (masking, row filters).

    Raises PermissionError when any table is denied or missing from Shield's
    answer (``access_denial``). Shield transport errors
    propagate unchanged (callers decide fail-open/closed).
    """
    from core.data_policies.client import get_shield_client

    groups = getattr(user, "groups", None) or []
    results, masking, row_filters = get_shield_client().evaluate_with_masking(
        user_id=str(user.id),
        user_groups=[str(g.id) for g in groups],
        is_super_admin=bool(getattr(user, "is_super_admin", False)),
        table_identifiers=list(tables),
        user_email=getattr(user, "email", "") or "",
        user_group_names=[g.name for g in groups if hasattr(g, "name")],
    )
    # L2/L7b: a table Shield did not explicitly allow (including one missing
    # from its answer) is denied.
    denial = access_denial(list(tables), results)
    if denial:
        raise PermissionError(denial)
    return masking, row_filters


def _on_shield_failure(exc: Exception) -> tuple[list, list]:
    from config.settings import is_shield_fail_open

    if is_shield_fail_open():
        logger.warning("Shield failed; SHIELD_FAIL_OPEN=true, policies dropped: %s", exc)
        return [], []
    logger.error("Shield failed; failing CLOSED: %s", exc)
    raise PolicyEngineUnavailable(
        "Data policy engine unavailable — read blocked to prevent returning "
        "unmasked or unfiltered data. Retry shortly."
    ) from exc


def _resolve_for(user: Any, tables: frozenset[str]) -> dict[str, TablePolicy]:
    if not tables or not _policies_enabled():
        return {}
    try:
        masking, row_filters = evaluate_user_policies(user, sorted(tables))
    except PermissionError:
        raise
    except Exception as exc:  # noqa: BLE001 - every Shield fault fails closed
        masking, row_filters = _on_shield_failure(exc)
    return policies_from_directives(masking, row_filters)


def resolver_for_user(user: Any) -> BoundResolver:
    """Resolver that evaluates Shield as ``user`` (an in-hand CurrentUser)."""
    return BoundResolver(lambda tables: _resolve_for(user, tables), Viewer.of(user))


def _load_user(user_id: str) -> Any:
    """Load a principal by id: a platform user, else a service account (M6).

    Service accounts come back as the CurrentUser shape their API keys
    resolve to (never super admin); unknown, inactive or expired accounts
    give None.
    """
    from uuid import UUID

    from config.settings import get_app_db_uri
    from core.auth_repository import AuthRepository

    repo = AuthRepository(get_app_db_uri())
    principal_id = UUID(str(user_id))
    user = repo.get_user(principal_id)
    if user is not None:
        return user
    return repo.get_service_account_user(principal_id)


def owner_is_active(owner: Any) -> bool:
    """Platform users carry ``is_active``; a loaded service account is active
    by construction (the loader drops inactive/expired accounts)."""
    if owner is None:
        return False
    active = getattr(owner, "is_active", None)
    if active is None:
        return bool(getattr(owner, "is_service_account", False))
    return bool(active)


OWNER_LAKE_READ_DENIED = (
    "Query access required: the owner of this job lacks reader access to the "
    "query module, so it cannot read lake tables."
)


def resolver_for_owner(
    owner_id: Optional[Any], *, load_user: Callable[[str], Any] = _load_user,
    lake_gate: bool = False,
) -> BoundResolver:
    """Resolver that evaluates Shield as the owner ``owner_id`` (a user or a
    service account), loaded at run time.

    The owner's *current* groups/admin flag apply. No owner, an unknown owner
    or an inactive owner fails closed (PermissionError) whenever data policies
    are enabled.

    ``lake_gate`` (owner-run jobs, M1): the first lake read also applies the
    CAT-253 lake-read rule to the owner in the current gate mode
    (core.lake_read_gate); an enforced denial raises PermissionError.
    """
    cache: dict[str, Any] = {}

    def owner() -> Any:
        if "user" not in cache:
            user = load_user(str(owner_id)) if owner_id is not None else None
            if not owner_is_active(user):
                raise PermissionError(
                    NO_OWNER_MESSAGE if owner_id is None
                    else f"Owner {owner_id} is unknown or inactive; access denied."
                )
            cache["user"] = user
        return cache["user"]

    def check_gate() -> None:
        if "gate" not in cache:
            if not _owner_passes_lake_gate(owner):
                raise PermissionError(OWNER_LAKE_READ_DENIED)
            cache["gate"] = True

    def resolve(tables: frozenset[str]) -> dict[str, TablePolicy]:
        if not tables:
            return {}
        if lake_gate:
            check_gate()
        if not _policies_enabled():
            return {}
        return _resolve_for(owner(), tables)

    viewer = Viewer(str(owner_id)) if owner_id is not None else None
    return _OwnerResolver(resolve, viewer, owner)


def _owner_passes_lake_gate(owner: Callable[[], Any]) -> bool:
    """Lake-read rule for a job owner; the owner is loaded only when the gate
    is not off. An unknown/inactive owner is "no principal"."""
    from core import lake_read_gate

    if lake_read_gate.gate_mode() == "off":
        return True
    try:
        principal = owner()
    except PermissionError:
        principal = None
    return lake_read_gate.lake_read_allowed(principal, context="job owner")


def apply_caller_policy(table_id: str, source: Any, resolver: PolicyResolver) -> Any:
    """Apply ``resolver``'s Shield policy for one table to in-hand Arrow data.

    For reads that do not go through the query engine (fusion hot tier,
    entity context): deny raises PermissionError, masks and row filters are
    applied by the registration-time machinery (``apply_policy``).
    """
    from core.data_policies.enforcement import apply_policy, policy_for

    policies = resolver(frozenset({table_id.lower()}))
    return apply_policy(table_id, source, policy_for(policies, table_id))


class _OwnerResolver(BoundResolver):
    """Owner resolver: its viewer gains the owner's groups once loaded."""

    def __init__(self, resolve: PolicyResolver, viewer: Optional[Viewer], owner: Callable[[], Any]):
        super().__init__(resolve, viewer)
        self._owner = owner

    @property
    def viewer(self) -> Optional[Viewer]:  # type: ignore[override]
        if self._viewer is None:
            return None
        try:
            return Viewer.of(self._owner())
        except PermissionError:
            return self._viewer

    @viewer.setter
    def viewer(self, value: Optional[Viewer]) -> None:
        self._viewer = value

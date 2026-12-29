"""App-role -> GBAC group mapping engine (spec §7, C4, C7, C11).

* Desired groups = groups matched by the token's access values, minus any
  group above the ceiling (skipped and logged at apply time).
* Managed rows (``added_via = 'idp:<provider>'``) not desired are removed;
  desired groups without a row are inserted. Manual rows are never touched.
* Ceiling: Platform Administrators, and any group whose role or overrides grant
  contributor/admin on ``user_management``, cannot be mapped. Mappings never
  write ``users.is_super_admin``.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Iterable, Optional, Protocol

from core.sso.repository import PLATFORM_ADMINISTRATORS_GROUP_ID
from models.auth import AuditEventType

logger = logging.getLogger(__name__)

C11_SEED = (
    ("Catalyst.DataEngineer", "Data Engineers"),
    ("Catalyst.BusinessAnalyst", "Business Analysts"),
    ("Catalyst.DataScientist", "Data Scientists"),
    ("Catalyst.Viewer", "Viewers"),
)


class MappingStore(Protocol):  # the repository methods this module needs
    def mapped_group_ids(self, provider_id: str, values: Iterable[str]) -> set[str]: ...
    def escalating_group_ids(self, group_ids: Iterable[str]) -> set[str]: ...
    def managed_group_ids(self, user_id: str, provider_id: str) -> set[str]: ...
    def add_managed_memberships(self, user_id: str, provider_id: str, group_ids: Iterable[str]) -> set[str]: ...
    def remove_managed_memberships(self, user_id: str, provider_id: str, group_ids: Iterable[str]) -> set[str]: ...
    def audit(self, event_type: AuditEventType, **kwargs: Any) -> None: ...


@dataclass(frozen=True)
class AccessChange:
    added: frozenset[str]
    removed: frozenset[str]
    refused: frozenset[str]  # desired but above the ceiling

    @property
    def changed(self) -> bool:
        return bool(self.added or self.removed)


def unmappable_group_ids(store: MappingStore, group_ids: Iterable[str]) -> set[str]:
    """The groups (of those given) above the mapping ceiling."""
    group_ids = {str(g) for g in group_ids}
    blocked = {g for g in group_ids if g.lower() == PLATFORM_ADMINISTRATORS_GROUP_ID}
    return blocked | store.escalating_group_ids(group_ids - blocked)


def is_group_mappable(store: MappingStore, group_id: str) -> bool:
    return not unmappable_group_ids(store, [group_id])


def desired_groups(store: MappingStore, provider_id: str, values: Iterable[str]) -> tuple[set[str], set[str]]:
    """(allowed desired groups, refused-by-ceiling groups)."""
    matched = store.mapped_group_ids(provider_id, values)
    refused = unmappable_group_ids(store, matched) if matched else set()
    return matched - refused, refused


def plan_membership(desired: set[str], managed: set[str]) -> tuple[set[str], set[str]]:
    """(to insert, to delete) — pure."""
    return desired - managed, managed - desired


def invalidate_permission_cache(supabase_id: Optional[str]) -> None:
    """Drop this process's cached resolutions; other pods age out within the cache TTL."""
    try:
        from api.middleware.auth import get_credential_resolver

        resolver = get_credential_resolver()
        resolver.invalidate_auth_caches()
        if supabase_id:
            from uuid import UUID

            resolver._user_cache.pop(UUID(supabase_id), None)
    except Exception as exc:  # cache hygiene must never fail a sign-in
        logger.warning("Permission cache invalidation failed: %s", type(exc).__name__)


def apply_idp_access(store: MappingStore, *, user_id: str, provider_id: str, values: Iterable[str],
                     supabase_id: Optional[str] = None) -> AccessChange:
    desired, refused = desired_groups(store, provider_id, list(values))
    if refused:
        logger.warning("SSO mapping skipped %d group(s) above the ceiling for provider %s",
                       len(refused), provider_id)
    managed = store.managed_group_ids(user_id, provider_id)
    to_add, to_remove = plan_membership(desired, managed)
    added = store.add_managed_memberships(user_id, provider_id, to_add) if to_add else set()
    removed = store.remove_managed_memberships(user_id, provider_id, to_remove) if to_remove else set()
    change = AccessChange(frozenset(added), frozenset(removed), frozenset(refused))
    if change.changed:
        store.audit(AuditEventType.SSO_MEMBERSHIP_CHANGED, user_id=user_id,
                    details={"provider_id": provider_id, "added": sorted(added),
                             "removed": sorted(removed), "via": "idp"})
        invalidate_permission_cache(supabase_id)
    return change


def seed_default_mappings(store: Any, provider_id: str, actor_id: Optional[str]) -> list[dict]:
    """C11: seed the four role mappings by group name (missing groups skipped)."""
    ids_by_name = store.group_ids_by_name([name for _, name in C11_SEED])
    candidates = {ids_by_name[name] for _, name in C11_SEED if name in ids_by_name}
    blocked = unmappable_group_ids(store, candidates)
    created = []
    for claim_value, name in C11_SEED:
        group_id = ids_by_name.get(name)
        if group_id is None or group_id in blocked:
            continue
        row = store.create_mapping(provider_id, claim_value, group_id, actor_id)
        if row:
            created.append(row)
    return created

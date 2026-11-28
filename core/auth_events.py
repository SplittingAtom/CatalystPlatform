"""Identity events on the Event Hub (CAT-198).

The single place that turns an auth audit-log write into an Event Hub event
on the ``events:auth`` stream. The auth repositories call
``record_audit_event`` right after every ``auth_audit_log`` INSERT; this
module decides which audit types become events (``map_audit_event``) and
publishes them **after the surrounding transaction commits**
(``after_commit``), so a rolled-back change is never announced.

Publishing is fire-and-forget: a failure is logged and counted in
``catalyst_auth_events_publish_failures_total{event_type}`` and never fails
the request. Payloads carry only explicitly chosen fields (ids, emails the
event is about, reasons); IP addresses and user agents from the audit row
are never copied.

Stream access: ``events:auth`` is readable with ``user_management:contributor`` (CAT-213)
(core/event_stream_access.py). It never reaches the durable Iceberg event
log (``NEVER_PERSISTED_STREAMS``, CAT-208) because the lake has no per-table
ACL; auth_audit_log is the durable record. See docs/event-hub.md.
"""

from __future__ import annotations

import logging
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Callable, Iterator, Mapping, Optional
from uuid import UUID

from core import event_types as et
from core.event_publishers import publish_auth_event
from models.auth import AuditEventType

logger = logging.getLogger(__name__)

SYSTEM_ACTOR = "system"


@dataclass(frozen=True)
class IdentityEvent:
    """One identity event, ready to publish."""

    event_type: str
    subject_type: str
    subject_id: str
    actor_id: str = SYSTEM_ACTOR
    actor_name: str = ""
    data: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "data", MappingProxyType(dict(self.data)))


@dataclass(frozen=True)
class _AuditRow:
    """The audit write being mapped (normalised inputs)."""

    event_type: AuditEventType
    actor_id: str
    service_account_id: Optional[str]
    details: Mapping[str, Any]

    def get(self, key: str) -> Any:
        return self.details.get(key)

    def event(self, event_type: str, subject_type: str, subject_id: Any,
              data: Optional[dict[str, Any]] = None, actor_name: str = "") -> IdentityEvent:
        clean = {k: v for k, v in (data or {}).items() if v is not None}
        return IdentityEvent(event_type, subject_type, str(subject_id), self.actor_id,
                             actor_name, clean)


# ---------------------------------------------------------------------------
# Mapping: AuditEventType -> identity events
# ---------------------------------------------------------------------------

# Fields of a user update that change what the user may do.
_PERMISSION_FIELDS = ("role_id", "is_super_admin", "group_ids")


def _changed(change: Any) -> bool:
    return isinstance(change, Mapping) and change.get("from") != change.get("to")


def _user_created(r: _AuditRow) -> tuple[IdentityEvent, ...]:
    user_id, email = r.get("created_user_id"), r.get("created_user_email")
    if not (user_id or email):
        return ()
    return (r.event(et.USER_CREATED, "user", user_id or email,
                    {"target_user_id": user_id, "target_email": email}),)


def _user_deleted(r: _AuditRow) -> tuple[IdentityEvent, ...]:
    user_id = r.get("deleted_user_id")
    if not user_id:
        return ()
    event_type = et.USER_DELETED if r.get("hard") is True else et.USER_DEACTIVATED
    return (r.event(event_type, "user", user_id, {"target_user_id": user_id}),)


def _user_updated(r: _AuditRow) -> tuple[IdentityEvent, ...]:
    user_id, changes = r.get("updated_user_id"), r.get("changes")
    if not user_id or not isinstance(changes, Mapping):
        return ()
    events = []
    active = changes.get("is_active")
    if _changed(active):
        kind = et.USER_REACTIVATED if active.get("to") else et.USER_DEACTIVATED
        events.append(r.event(kind, "user", user_id, {"target_user_id": user_id}))
    for name in _PERMISSION_FIELDS:
        if _changed(changes.get(name)):
            events.append(r.event(et.PERMISSION_CHANGED, "user", user_id,
                                  {"target_user_id": user_id, "reason": name}))
    return tuple(events)


def _role_permissions(r: _AuditRow, reason: str) -> tuple[IdentityEvent, ...]:
    role_id = r.get("role_id")
    if not role_id:
        return ()
    return (r.event(et.PERMISSION_CHANGED, "role", role_id, {"role_id": role_id, "reason": reason}),)


def _role_updated(r: _AuditRow) -> tuple[IdentityEvent, ...]:
    return _role_permissions(r, "permissions") if r.get("permissions_changed") is True else ()


def _group_permission_events(r: _AuditRow) -> list[IdentityEvent]:
    group_id = r.get("group_id")
    reasons = [name for flag, name in (("permissions_changed", "permissions"),
                                       ("members_changed", "members")) if r.get(flag) is True]
    return [r.event(et.PERMISSION_CHANGED, "group", group_id, {"group_id": group_id, "reason": reason})
            for reason in reasons] if group_id else []


def _group_updated(r: _AuditRow) -> tuple[IdentityEvent, ...]:
    return tuple(_group_permission_events(r))


def _group_role(event_type: str) -> Callable[[_AuditRow], tuple[IdentityEvent, ...]]:
    def mapper(r: _AuditRow) -> tuple[IdentityEvent, ...]:
        group_id = r.get("group_id")
        if not group_id:
            return ()
        role_event = r.event(event_type, "group", group_id, {
            "group_id": group_id, "old_role_id": r.get("old_role_id"),
            "new_role_id": r.get("new_role_id")})
        return (role_event, *_group_permission_events(r))
    return mapper


def _deleted(subject: str) -> Callable[[_AuditRow], tuple[IdentityEvent, ...]]:
    def mapper(r: _AuditRow) -> tuple[IdentityEvent, ...]:
        subject_id = r.get(f"{subject}_id")
        if not subject_id:
            return ()
        return (r.event(et.PERMISSION_CHANGED, subject, subject_id,
                        {f"{subject}_id": subject_id, "reason": "deleted"}),)
    return mapper


def _permission_changed(r: _AuditRow) -> tuple[IdentityEvent, ...]:
    for key, subject in (("target_user_id", "user"), ("role_id", "role"), ("group_id", "group")):
        if r.get(key):
            return (r.event(et.PERMISSION_CHANGED, subject, r.get(key),
                            {key: r.get(key), "reason": r.get("reason") or "changed"}),)
    return ()


def _service_key(event_type: str) -> Callable[[_AuditRow], tuple[IdentityEvent, ...]]:
    def mapper(r: _AuditRow) -> tuple[IdentityEvent, ...]:
        account_id = r.service_account_id or r.get("service_account_id")
        if not account_id:
            return ()
        return (r.event(event_type, "service_account", account_id,
                        {"service_account_id": account_id, "account_name": r.get("account_name")}),)
    return mapper


def _personal_key(event_type: str, default_reason: str) -> Callable[[_AuditRow], tuple[IdentityEvent, ...]]:
    def mapper(r: _AuditRow) -> tuple[IdentityEvent, ...]:
        key_id, owner = r.get("key_id"), r.actor_id
        data = {"owner_user_id": owner, "key_name": r.get("key_name"),
                "keys_revoked": r.get("keys_revoked"), "reason": r.get("reason") or default_reason}
        if key_id:
            return (r.event(event_type, "personal_key", key_id, {"key_id": key_id, **data}),)
        if owner != SYSTEM_ACTOR:  # bulk revocation: the subject is the key owner
            return (r.event(event_type, "user", owner, data),)
        return ()
    return mapper


def _user_groups_synced(r: _AuditRow) -> tuple[IdentityEvent, ...]:
    user_id = r.get("target_user_id") or (r.actor_id if r.actor_id != SYSTEM_ACTOR else None)
    return (r.event(et.USER_GROUPS_SYNCED, "user", user_id, {"target_user_id": user_id}),) if user_id else ()


def _group_synced(r: _AuditRow) -> tuple[IdentityEvent, ...]:
    group_id = r.get("group_id")
    return (r.event(et.GROUP_SYNCED, "group", group_id, {"group_id": group_id, "source": "idp"}),) if group_id else ()


def _login(r: _AuditRow) -> tuple[IdentityEvent, ...]:
    # The actor is the Catalyst user; an unsynced user falls back to the IdP subject.
    actor = r.actor_id if r.actor_id != SYSTEM_ACTOR else r.get("external_id")
    if not actor:
        return ()
    email = r.get("email") or ""
    return (IdentityEvent(et.USER_LOGIN, "user", email or str(actor), str(actor), email),)


def _password_change(r: _AuditRow) -> tuple[IdentityEvent, ...]:
    user_id = r.get("target_user_id")
    if r.get("reset_by_admin") is not True or not user_id:
        return ()  # self-service changes have no event yet
    return (r.event(et.USER_PASSWORD_RESET, "user", user_id,
                    {"target_user_id": user_id, "target_email": r.get("target_email")}),)


_MAPPERS: dict[AuditEventType, Callable[[_AuditRow], tuple[IdentityEvent, ...]]] = {
    AuditEventType.USER_CREATED: _user_created,
    AuditEventType.USER_DELETED: _user_deleted,
    AuditEventType.USER_UPDATED: _user_updated,
    AuditEventType.ROLE_UPDATED: _role_updated,
    AuditEventType.ROLE_DELETED: _deleted("role"),
    AuditEventType.GROUP_UPDATED: _group_updated,
    AuditEventType.GROUP_DELETED: _deleted("group"),
    AuditEventType.GROUP_ROLE_ASSIGNED: _group_role(et.GROUP_ROLE_ASSIGNED),
    AuditEventType.GROUP_ROLE_REMOVED: _group_role(et.GROUP_ROLE_REMOVED),
    AuditEventType.PERMISSION_CHANGED: _permission_changed,
    AuditEventType.API_KEY_REVOKED: _service_key(et.APIKEY_REVOKED),
    AuditEventType.API_KEY_ROTATED: _service_key(et.APIKEY_ROTATED),
    AuditEventType.PERSONAL_KEY_REVOKED: _personal_key(et.PERSONAL_KEY_REVOKED, "revoked"),
    AuditEventType.PERSONAL_KEYS_REVOKED_PASSWORD_CHANGE: _personal_key(et.PERSONAL_KEY_REVOKED, "password_change"),
    AuditEventType.PERSONAL_KEY_ROTATED: _personal_key(et.PERSONAL_KEY_ROTATED, "rotated"),
    AuditEventType.USER_GROUP_SYNC: _user_groups_synced,
    AuditEventType.GROUP_SYNC_FROM_IDP: _group_synced,
    AuditEventType.LOGIN_SUCCESS: _login,
    AuditEventType.PASSWORD_CHANGE: _password_change,
}

# Every event type this module can publish (asserted against the stream allowlist).
PUBLISHED_EVENT_TYPES: tuple[str, ...] = (
    et.USER_CREATED, et.USER_DELETED, et.USER_DEACTIVATED, et.USER_REACTIVATED,
    et.USER_LOGIN, et.USER_PASSWORD_RESET, et.USER_GROUPS_SYNCED, et.PERMISSION_CHANGED,
    et.GROUP_ROLE_ASSIGNED, et.GROUP_ROLE_REMOVED, et.GROUP_SYNCED,
    et.APIKEY_REVOKED, et.APIKEY_ROTATED, et.PERSONAL_KEY_REVOKED, et.PERSONAL_KEY_ROTATED,
)


def map_audit_event(
    event_type: AuditEventType,
    *,
    actor_id: Optional[UUID | str],
    service_account_id: Optional[UUID | str],
    details: Optional[Mapping[str, Any]],
) -> tuple[IdentityEvent, ...]:
    """The identity events an audit write produces (empty for unmapped types)."""
    mapper = _MAPPERS.get(event_type)
    if mapper is None:
        return ()
    row = _AuditRow(
        event_type=event_type,
        actor_id=str(actor_id) if actor_id else SYSTEM_ACTOR,
        service_account_id=str(service_account_id) if service_account_id else None,
        details=details if isinstance(details, Mapping) else {},
    )
    return mapper(row)


# ---------------------------------------------------------------------------
# After-commit staging and fire-and-forget publishing
# ---------------------------------------------------------------------------

_pending: ContextVar[Optional[list[IdentityEvent]]] = ContextVar("auth_events_pending", default=None)


@contextmanager
def after_commit() -> Iterator[None]:
    """Stage identity events recorded inside the block; publish them on clean exit.

    Wrap it around a repository transaction so events go out only after the
    commit. An exception (rollback) discards them. Scopes nest: each flushes
    its own events when its own transaction commits.
    """
    staged: list[IdentityEvent] = []
    token = _pending.set(staged)
    try:
        yield
    finally:
        _pending.reset(token)
    for event in staged:  # reached only when the block (and its commit) succeeded
        publish(event)


def record_audit_event(
    event_type: AuditEventType,
    *,
    actor_id: Optional[UUID | str] = None,
    service_account_id: Optional[UUID | str] = None,
    details: Optional[Mapping[str, Any]] = None,
) -> None:
    """Called after an auth_audit_log INSERT. Never raises."""
    try:
        events = map_audit_event(event_type, actor_id=actor_id,
                                 service_account_id=service_account_id, details=details)
    except Exception as e:
        logger.warning("Identity event mapping failed for %s: %s", event_type, type(e).__name__)
        return
    staged = _pending.get()
    for event in events:
        if staged is None:
            publish(event)
        else:
            staged.append(event)


def _hub_available() -> bool:
    """False when the Event Hub is disabled (not a failure); True if unsure."""
    try:
        from core.event_hub import get_event_hub

        return get_event_hub() is not None
    except Exception:
        return True


def _count_failure(event_type: str) -> None:
    try:
        from core.metrics import AUTH_EVENTS_PUBLISH_FAILURES

        AUTH_EVENTS_PUBLISH_FAILURES.labels(event_type=event_type).inc()
    except Exception:
        pass


def publish(event: IdentityEvent) -> None:
    """Publish one identity event. Fire-and-forget: never raises."""
    if not _hub_available():
        return
    try:
        published = publish_auth_event(
            event_type=event.event_type,
            user_id=event.actor_id,
            user_email=event.actor_name or (SYSTEM_ACTOR if event.actor_id == SYSTEM_ACTOR else ""),
            subject_type=event.subject_type,
            subject_identifier=event.subject_id,
            data=dict(event.data),
        )
    except Exception as e:
        logger.debug("Identity event publisher raised: %s", type(e).__name__)
        published = False
    if not published:
        logger.warning("Identity event publish failed: %s (%s)", event.event_type, event.subject_type)
        _count_failure(event.event_type)

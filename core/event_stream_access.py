"""GBAC stream access control for the Event Hub.

Maps each stream to the required Module and AccessLevel for
read (subscribe) and write (publish) operations per spec Section 9.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from core.event_hub import FIREHOSE_STREAM
from core.permissions import has_access
from models.auth import AccessLevel, Module

if TYPE_CHECKING:
    from models.auth import CurrentUser


# Stream -> (Module, AccessLevel) for reading/subscribing
STREAM_READ_ACCESS: dict[str, tuple[Module, AccessLevel]] = {
    "events:catalog": ("catalog", AccessLevel.READER),
    "events:schema": ("catalog", AccessLevel.READER),
    "events:ingestion": ("ingestion", AccessLevel.READER),
    "events:query": ("query", AccessLevel.READER),
    # Identity events carry admin password resets, deactivations and
    # permission changes with target emails: same tier as listing users
    # (CAT-213). Webhook owners are re-checked against this at dispatch.
    "events:auth": ("user_management", AccessLevel.CONTRIBUTOR),
    "events:config": ("configurations", AccessLevel.READER),
    "events:scheduler": ("scheduler", AccessLevel.READER),
    "events:workloads": ("scheduler", AccessLevel.READER),
    "events:storage": ("catalog", AccessLevel.CONTRIBUTOR),
    "events:system": ("configurations", AccessLevel.READER),
    # Model Gateway usage/attribution (WS 3a9ef509). Behind a platform-level
    # grant rather than a data-module one because the stream carries token
    # spend attributed to OTHER users — reading it is an admin concern, not a
    # side effect of holding catalog or query access.
    "events:models": ("configurations", AccessLevel.READER),
    "events:features": ("features", AccessLevel.READER),
    # Foundry streams (CAT-396). The module grant only opens the stream; each
    # entry is then delivered by Workspace membership (core/event_scope.py).
    # They are deliberately absent from STREAM_PUBLISH_ACCESS: the Workspace
    # an event claims is what the filter trusts, so only the platform's own
    # publishers (and super admins) may write there.
    "events:serving": ("workspaces", AccessLevel.READER),
    "events:compute": ("workspaces", AccessLevel.READER),
    "agents:tasks": ("agents", AccessLevel.READER),
    "agents:results": ("agents", AccessLevel.READER),
    "agents:messages": ("agents", AccessLevel.READER),
    "agents:status": ("agents", AccessLevel.READER),
}

# Stream -> (Module, AccessLevel) for publishing.
# events:all is deliberately absent — nobody publishes to the firehose
# directly; it is fed by the mirror inside EventHub.publish().
STREAM_PUBLISH_ACCESS: dict[str, tuple[Module, AccessLevel]] = {
    "events:catalog": ("catalog", AccessLevel.CONTRIBUTOR),
    "events:schema": ("catalog", AccessLevel.CONTRIBUTOR),
    "events:ingestion": ("ingestion", AccessLevel.CONTRIBUTOR),
    "events:query": ("query", AccessLevel.CONTRIBUTOR),
    # Identity events are produced by core/auth_events.py from audit writes.
    # REST publishing needs the admin level (ADR 0001; only super admins hold
    # it today) so a user_management contributor cannot forge a
    # permission.changed or user.deactivated (CAT-198 review).
    "events:auth": ("user_management", AccessLevel.ADMIN),
    "events:config": ("configurations", AccessLevel.CONTRIBUTOR),
    "events:scheduler": ("scheduler", AccessLevel.CONTRIBUTOR),
    "events:workloads": ("scheduler", AccessLevel.CONTRIBUTOR),
    "events:storage": ("catalog", AccessLevel.CONTRIBUTOR),
    "events:system": ("configurations", AccessLevel.CONTRIBUTOR),
    "events:models": ("configurations", AccessLevel.CONTRIBUTOR),
    "events:features": ("features", AccessLevel.CONTRIBUTOR),
    "agents:tasks": ("agents", AccessLevel.CONTRIBUTOR),
    "agents:results": ("agents", AccessLevel.CONTRIBUTOR),
    "agents:messages": ("agents", AccessLevel.CONTRIBUTOR),
    "agents:status": ("agents", AccessLevel.CONTRIBUTOR),
}


# Streams whose webhook subscriptions are re-authorized against the CURRENT
# owner permissions on every dispatch (subscriptions outlive permission
# changes; these streams carry data other users must not be able to forward).
REAUTHORIZE_AT_DISPATCH: frozenset[str] = frozenset(
    {"events:auth", "events:serving", "events:compute"})


def filter_accessible_streams(
    streams: list[str],
    user: "CurrentUser",
    access_map: dict[str, tuple[Module, AccessLevel]],
) -> list[str]:
    """Filter streams to only those the user has access to.

    When the user is a super admin, all streams are returned.

    Args:
        streams: List of stream keys to check.
        user: The current authenticated user.
        access_map: Either STREAM_READ_ACCESS or STREAM_PUBLISH_ACCESS.

    Returns:
        Subset of streams the user can access.
    """
    if user.is_super_admin:
        return list(streams)

    accessible = []
    for stream in streams:
        if stream == FIREHOSE_STREAM:
            # Compositional rule: the firehose carries every stream, so
            # it is readable only by callers who pass EVERY entry in the
            # read map (e.g. a fully-privileged agent service account).
            # It is never publishable — absent from STREAM_PUBLISH_ACCESS.
            if access_map is STREAM_READ_ACCESS and all(
                has_access(user, module, level)
                for module, level in STREAM_READ_ACCESS.values()
            ):
                accessible.append(stream)
            continue
        requirement = access_map.get(stream)
        if requirement is None:
            continue
        module, level = requirement
        if has_access(user, module, level):
            accessible.append(stream)
    return accessible

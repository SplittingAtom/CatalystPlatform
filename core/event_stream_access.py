"""GBAC stream access control for the Event Hub.

Maps each stream to the required Module and AccessLevel for
read (subscribe) and write (publish) operations per spec Section 9.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from models.auth import AccessLevel, Module

if TYPE_CHECKING:
    from models.auth import CurrentUser


# Stream -> (Module, AccessLevel) for reading/subscribing
STREAM_READ_ACCESS: dict[str, tuple[Module, AccessLevel]] = {
    "events:catalog": (Module.CATALOG, AccessLevel.READER),
    "events:schema": (Module.CATALOG, AccessLevel.READER),
    "events:ingestion": (Module.INGESTION, AccessLevel.READER),
    "events:query": (Module.QUERY, AccessLevel.READER),
    "events:auth": (Module.USER_MANAGEMENT, AccessLevel.READER),
    "events:config": (Module.CONFIGURATIONS, AccessLevel.READER),
    "events:scheduler": (Module.SCHEDULER, AccessLevel.READER),
    "events:workloads": (Module.SCHEDULER, AccessLevel.READER),
    "events:storage": (Module.CATALOG, AccessLevel.CONTRIBUTOR),
    "events:system": (Module.CONFIGURATIONS, AccessLevel.READER),
}

# Stream -> (Module, AccessLevel) for publishing
STREAM_PUBLISH_ACCESS: dict[str, tuple[Module, AccessLevel]] = {
    "events:catalog": (Module.CATALOG, AccessLevel.CONTRIBUTOR),
    "events:schema": (Module.CATALOG, AccessLevel.CONTRIBUTOR),
    "events:ingestion": (Module.INGESTION, AccessLevel.CONTRIBUTOR),
    "events:query": (Module.QUERY, AccessLevel.CONTRIBUTOR),
    "events:auth": (Module.USER_MANAGEMENT, AccessLevel.CONTRIBUTOR),
    "events:config": (Module.CONFIGURATIONS, AccessLevel.CONTRIBUTOR),
    "events:scheduler": (Module.SCHEDULER, AccessLevel.CONTRIBUTOR),
    "events:workloads": (Module.SCHEDULER, AccessLevel.CONTRIBUTOR),
    "events:storage": (Module.CATALOG, AccessLevel.CONTRIBUTOR),
    "events:system": (Module.CONFIGURATIONS, AccessLevel.CONTRIBUTOR),
}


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
        requirement = access_map.get(stream)
        if requirement is None:
            continue
        module, level = requirement
        if user.effective_permissions.has_access(module, level):
            accessible.append(stream)
    return accessible

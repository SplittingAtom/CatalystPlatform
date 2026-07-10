"""GBAC stream access control for the Event Hub.

Maps each stream to the required Module and AccessLevel for
read (subscribe) and write (publish) operations per spec Section 9.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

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
    "events:auth": ("user_management", AccessLevel.READER),
    "events:config": ("configurations", AccessLevel.READER),
    "events:scheduler": ("scheduler", AccessLevel.READER),
    "events:workloads": ("scheduler", AccessLevel.READER),
    "events:storage": ("catalog", AccessLevel.CONTRIBUTOR),
    "events:system": ("configurations", AccessLevel.READER),
}

# Stream -> (Module, AccessLevel) for publishing
STREAM_PUBLISH_ACCESS: dict[str, tuple[Module, AccessLevel]] = {
    "events:catalog": ("catalog", AccessLevel.CONTRIBUTOR),
    "events:schema": ("catalog", AccessLevel.CONTRIBUTOR),
    "events:ingestion": ("ingestion", AccessLevel.CONTRIBUTOR),
    "events:query": ("query", AccessLevel.CONTRIBUTOR),
    "events:auth": ("user_management", AccessLevel.CONTRIBUTOR),
    "events:config": ("configurations", AccessLevel.CONTRIBUTOR),
    "events:scheduler": ("scheduler", AccessLevel.CONTRIBUTOR),
    "events:workloads": ("scheduler", AccessLevel.CONTRIBUTOR),
    "events:storage": ("catalog", AccessLevel.CONTRIBUTOR),
    "events:system": ("configurations", AccessLevel.CONTRIBUTOR),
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
        if has_access(user, module, level):
            accessible.append(stream)
    return accessible

"""Location rules for tables written through the Iceberg REST catalog (CAT-287 H1).

STS credentials are scoped to a table's location, and a purge-drop deletes
under it, so a caller with ``catalog:write`` must not be able to point a
table at a directory it does not own. These pure helpers back the adapter's
create / register / commit checks:

* a table location may not be a tier warehouse root or an ancestor of it;
* a new table's location may not equal, contain, or sit inside another
  registered table's location (compared at a ``/`` boundary, ``s3a``/``s3n``
  treated as ``s3``);
* commits may not move a table (``set-location`` to a different place) or
  point its ``write.*.path`` properties outside the table location;
* with STS on, new locations must be the canonical
  ``<warehouse>/<namespace>/<table>`` or below it.

Internal writers (ingestion, CTAS, feature store, bucket adoption) use the
PyIceberg catalog directly and are not subject to these REST-only rules.
Messages are client-safe: they never name another table.
"""

from __future__ import annotations

import posixpath
from dataclasses import dataclass
from typing import Iterable, Mapping, Optional, Sequence
from urllib.parse import urlparse

from pyiceberg.table.update import SetLocationUpdate, SetPropertiesUpdate

PATH_PROPERTY_KEYS = frozenset({
    "write.data.path",
    "write.metadata.path",
    "write.object-storage.path",
    "write.folder-storage.path",
})
_SCHEME_ALIASES = {"s3a": "s3", "s3n": "s3"}
_METADATA_DIR = "metadata"


class LocationRejected(ValueError):
    """A table location breaks a REST location rule (maps to HTTP 400)."""


@dataclass(frozen=True)
class Footprint:
    """A storage prefix owned by a registered table."""

    identifier: str
    uri: str


def normalize_location(uri: Optional[str]) -> str:
    """``uri`` without trailing slashes, with ``s3a``/``s3n`` spelled ``s3``."""
    if not isinstance(uri, str) or not uri.strip():
        raise LocationRejected("table location is empty")
    parsed = urlparse(uri.strip())
    path = parsed.path.rstrip("/")
    if "//" in path or ".." in path.split("/") or "." in path.split("/"):
        raise LocationRejected("table location contains relative or empty path segments")
    scheme = _SCHEME_ALIASES.get(parsed.scheme.lower(), parsed.scheme.lower())
    return f"{scheme}://{parsed.netloc}{path}"


def is_same_or_under(child: str, parent: str) -> bool:
    """Whether ``child`` equals ``parent`` or sits below it at a ``/`` boundary."""
    c, p = normalize_location(child), normalize_location(parent)
    return c == p or c.startswith(p + "/")


def locations_overlap(a: str, b: str) -> bool:
    return is_same_or_under(a, b) or is_same_or_under(b, a)


def reject_warehouse_root(location: str, root: str) -> None:
    """Refuse the warehouse root itself or any ancestor of it."""
    if is_same_or_under(root, location):
        raise LocationRejected(
            "table location may not be the tier warehouse root or a parent of it")


def require_canonical(location: str, root: str, namespace: str, table: str) -> None:
    """Require ``<root>/<namespace>/<table>`` or a path below it."""
    canonical = f"{normalize_location(root)}/{namespace}/{table}"
    if not is_same_or_under(location, canonical):
        raise LocationRejected(
            f"table location must be under {canonical} while STS credential vending is on")


def footprints_from_rows(
    rows: Iterable[tuple[str, Optional[str]]],
) -> tuple[tuple[Footprint, ...], tuple[str, ...]]:
    """Footprints from catalog rows ``(identifier, metadata_location)``.

    A metadata file in ``<location>/metadata/`` gives the table location.
    Otherwise only its directory is known: it is kept as a footprint and the
    identifier is returned so the caller can load the real location.
    """
    footprints: list[Footprint] = []
    unknown: list[str] = []
    for identifier, metadata_location in rows:
        if not metadata_location:
            continue
        meta_dir = posixpath.dirname(normalize_location(metadata_location))
        if posixpath.basename(meta_dir) == _METADATA_DIR:
            footprints.append(Footprint(identifier, posixpath.dirname(meta_dir)))
        else:
            footprints.append(Footprint(identifier, meta_dir))
            unknown.append(identifier)
    return tuple(footprints), tuple(unknown)


def find_overlap(
    location: str, footprints: Sequence[Footprint], exclude: Optional[str] = None,
) -> Optional[str]:
    """Identifier of the first other table whose footprint overlaps ``location``."""
    for fp in footprints:
        if fp.identifier != exclude and locations_overlap(location, fp.uri):
            return fp.identifier
    return None


def check_path_properties(properties: Optional[Mapping[str, str]], location: str) -> None:
    """``write.*.path`` properties must stay inside the table location."""
    for key, value in (properties or {}).items():
        if key in PATH_PROPERTY_KEYS and not is_same_or_under(value, location):
            raise LocationRejected(f"property {key} must be inside the table location")


def check_commit_updates(updates: Iterable[object], location: str) -> None:
    """Refuse commits that move the table or its write paths elsewhere."""
    for update in updates:
        if isinstance(update, SetLocationUpdate):
            if normalize_location(update.location) != normalize_location(location):
                raise LocationRejected(
                    "set-location is not supported: tables cannot be moved through the "
                    "REST catalog")
        elif isinstance(update, SetPropertiesUpdate):
            check_path_properties(update.updates, location)


def registered_footprints(catalog: object) -> tuple[Footprint, ...]:
    """Footprints of every table in the catalog DB (``core.catalog.Catalog``).

    Tables whose metadata lives outside ``<location>/metadata`` are loaded so
    their real location counts too; if one cannot be loaded the check fails
    closed (``ValueError``) rather than miss an overlap.
    """
    footprints, unknown = footprints_from_rows(catalog.list_table_metadata_locations())
    loaded: list[Footprint] = []
    for identifier in unknown:
        try:
            location = catalog.get_table(identifier, use_cache=True).location()
        except Exception as exc:  # noqa: BLE001 - fail closed, reported to the caller
            raise ValueError(
                "cannot verify the table location against existing tables; retry later"
            ) from exc
        loaded.append(Footprint(identifier, normalize_location(location)))
    return (*footprints, *loaded)

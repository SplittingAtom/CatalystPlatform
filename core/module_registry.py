"""Module registry: protected modules as data, not code.

The registry is the source of truth for which modules exist in the GBAC
permission system. New Catalyst components register themselves here (or via
``POST /modules``) instead of requiring an enum change and a code release.

Layers:
- ``ModuleRegistryRepository`` — SQL access to ``public.modules``.
- ``ModuleRegistry`` — TTL-cached read view with a seed fallback so the
  permission system keeps working before the migration has run or when the
  app database is unreachable (it serves the last good data, then seeds).

See docs/specs/user-service-foundations.md (Workstream A).
"""

import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Callable, Iterable, Optional, Protocol

from core.base_repository import BaseRepository
from models.auth import MODULE_KEY_PATTERN, AccessLevel

logger = logging.getLogger(__name__)

_MODULE_KEY_RE = re.compile(MODULE_KEY_PATTERN)

# Action names a module may declare (ADR 0001, docs/adr/0001-permission-vocabulary.md).
ACTION_PATTERN = r"^[a-z][a-z0-9_]{0,31}$"
_ACTION_RE = re.compile(ACTION_PATTERN)

# Bundle (access level) names can never be action names, so a bundle is
# never mistaken for an action in a module:action string.
RESERVED_ACTION_NAMES: frozenset[str] = frozenset(level.value for level in AccessLevel)

DEFAULT_ACTIONS: tuple[str, ...] = ("read", "write", "manage")
DEFAULT_CACHE_TTL_SECONDS = 60.0


def is_valid_module_key(key: str) -> bool:
    """Check a module key against the registry naming rules.

    fullmatch, not match: ``$`` alone would accept a trailing newline.
    """
    return isinstance(key, str) and bool(_MODULE_KEY_RE.fullmatch(key))


def is_valid_action(name: str) -> bool:
    """Check an action name against the action grammar."""
    return isinstance(name, str) and bool(_ACTION_RE.fullmatch(name))


def validate_actions(
    actions: Iterable[str], *, allow_empty: bool = False
) -> tuple[str, ...]:
    """Validate a module's declared actions and return them as a tuple.

    Rules: non-empty (unless ``allow_empty``), no duplicates, each name
    matches ACTION_PATTERN and is not a reserved bundle name. Raises
    ValueError otherwise. Registration always requires at least one action;
    ``allow_empty`` exists for the inert form of a corrupt registry row.
    """
    if isinstance(actions, (str, bytes)):
        raise ValueError("actions must be a list of action names, not a string")
    declared = tuple(actions)
    # Type check first: unhashable items (dicts/lists from a corrupt JSONB
    # row) would otherwise raise TypeError from set() below.
    if not all(isinstance(name, str) for name in declared):
        raise ValueError("action names must be strings")
    if not declared and not allow_empty:
        raise ValueError("a module must declare at least one action")
    if len(set(declared)) != len(declared):
        raise ValueError("declared actions must be unique")
    for name in declared:
        if not is_valid_action(name):
            raise ValueError(f"invalid action name: must match {ACTION_PATTERN}")
        if name in RESERVED_ACTION_NAMES:
            raise ValueError(f"{name!r} is a reserved access-level name, not an action")
    return declared


class ProtectedModuleError(Exception):
    """Raised when an upsert targets a protected (seed) module."""

    def __init__(self, key: str):
        self.key = key
        super().__init__(f"Module {key!r} is protected and cannot be modified")


@dataclass(frozen=True)
class ModuleDef:
    """A registered module."""

    key: str
    display_name: str
    description: Optional[str] = None
    actions: tuple[str, ...] = DEFAULT_ACTIONS
    is_protected: bool = False

    def __post_init__(self) -> None:
        if not is_valid_module_key(self.key):
            raise ValueError(
                f"Invalid module key {self.key!r}: must match {MODULE_KEY_PATTERN}"
            )
        # Normalise to an immutable tuple (frozen dataclass: bypass setattr).
        # An empty tuple is the inert form (see ModuleRegistryRepository):
        # authorize() denies every action on it. Registration paths call
        # validate_actions() without allow_empty, so they never produce one.
        object.__setattr__(
            self, "actions", validate_actions(self.actions, allow_empty=True)
        )


# The modules that ship with the platform. Used to seed the database and as
# the fallback when the registry table is unavailable. Display names mirror
# the UI (catalog is branded "Neutron", shield is "Data Policies").
SEED_MODULES: tuple[ModuleDef, ...] = (
    ModuleDef("catalog", "Neutron", "Iceberg catalog: namespaces, tables, schemas", is_protected=True),
    ModuleDef("ingestion", "Ingestion", "Data ingestion pipelines and uploads", is_protected=True),
    ModuleDef("query", "Query", "SQL query execution against the lake", is_protected=True),
    ModuleDef("logs", "Logs", "Workload and platform logs", is_protected=True),
    ModuleDef("scheduler", "Scheduler", "Scheduled jobs and triggers", is_protected=True),
    ModuleDef("configurations", "Configurations", "Platform configuration management", is_protected=True),
    ModuleDef("user_management", "User Management", "Users, groups, roles, and API keys", is_protected=True),
    ModuleDef("shield", "Data Policies", "Row filters, masking, and data policies", is_protected=True),
    ModuleDef("workspaces", "Workspaces", "User workspaces and saved work", is_protected=True),
    ModuleDef("compute", "Compute", "Kubernetes workspace provisioning", is_protected=True),
    ModuleDef("agents", "Agents", "Agent coordination streams and event access", is_protected=True),
    ModuleDef("features", "Features", "Feature store: entities, feature views, training datasets", is_protected=True),
    # Read-only by design: it declares no other action, so no level grants more.
    ModuleDef("directory", "Service Directory", "For services: look up people, their status and groups (read-only)",
              actions=("read",), is_protected=True),
)


class ModuleRepositoryProtocol(Protocol):
    """What the registry needs from a repository (kept narrow for testing)."""

    def list_modules(self) -> list[ModuleDef]: ...

    def upsert_module(self, module: ModuleDef) -> ModuleDef: ...


class ModuleRegistryRepository(BaseRepository):
    """SQL access to the public.modules registry table."""

    def list_modules(self) -> list[ModuleDef]:
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT key, display_name, description, actions, is_protected
                FROM public.modules
                ORDER BY key
                """
            )
            rows = cursor.fetchall()
        return [self._row_to_module_tolerant(row) for row in rows]

    def upsert_module(self, module: ModuleDef) -> ModuleDef:
        with self._get_cursor() as cursor:
            # WHERE NOT modules.is_protected enforces protection in the
            # database itself — a stale registry cache cannot bypass it. A
            # protected conflict updates no row, so RETURNING yields nothing.
            cursor.execute(
                """
                INSERT INTO public.modules (key, display_name, description, actions, is_protected)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (key) DO UPDATE SET
                    display_name = EXCLUDED.display_name,
                    description = EXCLUDED.description,
                    actions = EXCLUDED.actions
                WHERE NOT modules.is_protected
                RETURNING key, display_name, description, actions, is_protected
                """,
                (
                    module.key,
                    module.display_name,
                    module.description,
                    json.dumps(list(module.actions)),
                    module.is_protected,
                ),
            )
            row = cursor.fetchone()
            if row is None:
                raise ProtectedModuleError(module.key)
            return self._row_to_module(row)

    def _row_to_module_tolerant(self, row: dict) -> ModuleDef:
        """Build a ModuleDef; a row with invalid actions becomes inert.

        A corrupt ``actions`` value must not fail the whole read (that drops
        the registry to the seed fallback) nor unregister the module (that
        would change existing require_access guards). The module stays
        registered but declares no actions, so authorize() denies every
        action on it (fail closed), and the problem is logged.
        """
        try:
            return self._row_to_module(row)
        except ValueError as e:
            logger.error(
                f"Module registry row {row['key']!r} has invalid actions; "
                f"treating it as declaring none: {e}"
            )
            return self._row_to_module({**row, "actions": []})

    def _row_to_module(self, row: dict) -> ModuleDef:
        actions = row["actions"]
        if isinstance(actions, str):
            actions = json.loads(actions)
        if not isinstance(actions, list):
            raise ValueError("actions column must be a JSON array")
        return ModuleDef(
            key=row["key"],
            display_name=row["display_name"],
            description=row["description"],
            actions=tuple(actions),
            is_protected=row["is_protected"],
        )


class ModuleRegistry:
    """TTL-cached view over the module registry with a seed fallback.

    Cache coherence across API workers is TTL-based: a module registered on
    one worker becomes visible on the others within ``ttl_seconds``. That lag
    is acceptable because registration happens at component startup, before
    any permission rows referencing the module exist.
    """

    def __init__(
        self,
        repository: Optional[ModuleRepositoryProtocol] = None,
        ttl_seconds: float = DEFAULT_CACHE_TTL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._repository = repository
        self._ttl_seconds = ttl_seconds
        self._clock = clock
        self._cache: Optional[tuple[ModuleDef, ...]] = None
        self._cache_loaded_at: Optional[float] = None

    def list_modules(self) -> tuple[ModuleDef, ...]:
        """Return all registered modules (cached)."""
        if self._cache is not None and not self._cache_expired():
            return self._cache

        if self._repository is None:
            return SEED_MODULES

        try:
            modules = tuple(self._repository.list_modules())
        except Exception as e:
            # Cache the served fallback so the hot path is not charged a
            # failing DB round-trip per request; retry once per TTL.
            self._cache_loaded_at = self._clock()
            if self._cache is not None:
                logger.error(f"Module registry refresh failed, serving stale data: {e}")
                return self._cache
            logger.error(f"Module registry unavailable, serving seed modules: {e}")
            self._cache = SEED_MODULES
            return SEED_MODULES

        if not modules:
            # An empty registry is invalid — the seed migration always inserts
            # the core modules — so treat it like a failed read and never
            # cache it.
            if self._cache is not None:
                logger.error("Module registry returned no rows, serving stale data")
                return self._cache
            logger.error("Module registry returned no rows, serving seed modules")
            return SEED_MODULES

        self._cache = modules
        self._cache_loaded_at = self._clock()
        return modules

    def module_keys(self) -> frozenset[str]:
        """Return the set of registered module keys."""
        return frozenset(m.key for m in self.list_modules())

    def get_module(self, key: str) -> Optional[ModuleDef]:
        """Return the registered module with this key, or None."""
        return next((m for m in self.list_modules() if m.key == key), None)

    def register(self, module: ModuleDef) -> ModuleDef:
        """Register (or update) a module and invalidate the cache."""
        if self._repository is None:
            raise RuntimeError(
                "Cannot register a module without a database-backed registry"
            )
        registered = self._repository.upsert_module(module)
        self.invalidate()
        return registered

    def invalidate(self) -> None:
        """Drop the cache; the next read reloads from the repository."""
        self._cache = None
        self._cache_loaded_at = None

    def _cache_expired(self) -> bool:
        if self._cache_loaded_at is None:
            return True
        return (self._clock() - self._cache_loaded_at) > self._ttl_seconds


# ----------------------------------------------------------------------------
# Process-wide registry instance
# ----------------------------------------------------------------------------

_registry: Optional[ModuleRegistry] = None
_registry_conn_string: Optional[str] = None


def get_module_registry() -> ModuleRegistry:
    """Return the shared ModuleRegistry, (re)built if settings changed."""
    global _registry, _registry_conn_string

    from config.settings import get_app_db_uri

    conn_string = get_app_db_uri()
    if _registry is None or conn_string != _registry_conn_string:
        repository = ModuleRegistryRepository(conn_string) if conn_string else None
        _registry = ModuleRegistry(repository=repository)
        _registry_conn_string = conn_string
    return _registry


def reset_module_registry() -> None:
    """Reset the shared registry (for tests)."""
    global _registry, _registry_conn_string
    _registry = None
    _registry_conn_string = None

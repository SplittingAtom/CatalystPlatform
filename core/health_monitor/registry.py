"""Auto-discovery plugin registry for health checks."""

import importlib
import logging
import pkgutil
from typing import Optional

from core.health_monitor.base_check import BaseHealthCheck

logger = logging.getLogger(__name__)

_registry: dict[str, type[BaseHealthCheck]] = {}
_discovered = False


def register_check(cls: type[BaseHealthCheck]) -> type[BaseHealthCheck]:
    """Class decorator that registers a health check by its check_key."""
    if not cls.check_key:
        raise ValueError(f"{cls.__name__} must define a non-empty check_key")
    _registry[cls.check_key] = cls
    logger.debug(f"Registered health check: {cls.check_key}")
    return cls


def _discover_checks() -> None:
    """Import all modules under core.health_monitor.checks/ to trigger registration."""
    global _discovered
    if _discovered:
        return

    import core.health_monitor.checks as checks_pkg

    for _importer, modname, _ispkg in pkgutil.iter_modules(checks_pkg.__path__):
        try:
            importlib.import_module(f"core.health_monitor.checks.{modname}")
        except Exception as e:
            logger.warning(f"Failed to import health check module {modname}: {e}")

    _discovered = True
    logger.info(f"Discovered {len(_registry)} health check(s): {list(_registry.keys())}")


def get_check(key: str) -> Optional[BaseHealthCheck]:
    """Get a check instance by key. Discovers on first call."""
    _discover_checks()
    cls = _registry.get(key)
    if cls is None:
        return None
    return cls()


def list_registered_keys() -> list[str]:
    """Return all registered check keys."""
    _discover_checks()
    return list(_registry.keys())

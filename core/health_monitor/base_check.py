"""Abstract base class for health checks."""

import abc
from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass
class CheckOutcome:
    """Result of a single health check execution."""

    passed: bool
    message: str = ""
    duration_ms: int = 0
    details: dict[str, Any] = field(default_factory=dict)
    pass_count: int = 1
    fail_count: int = 0


class BaseHealthCheck(abc.ABC):
    """Base class for all health checks.

    Subclasses must set ``check_key`` and implement ``run()``.
    Optionally implement ``heal()`` for self-healing capability.
    """

    check_key: str = ""

    @abc.abstractmethod
    def run(self, config_overrides: dict[str, Any]) -> CheckOutcome:
        """Execute the health check.

        Args:
            config_overrides: Check-specific configuration from the DB row.

        Returns:
            A CheckOutcome describing the result.
        """
        ...

    def heal(self, config_overrides: dict[str, Any]) -> tuple[bool, str]:
        """Attempt to heal a failing check.

        Returns:
            Tuple of (success, message). Default implementation is a no-op.
        """
        return False, "Healing not implemented for this check"

    @property
    def supports_healing(self) -> bool:
        """Whether this check has a real heal() implementation."""
        return type(self).heal is not BaseHealthCheck.heal

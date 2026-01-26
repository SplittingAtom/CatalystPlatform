"""Circuit breaker pattern for fault tolerance.

This module implements the circuit breaker pattern with optional distributed
state via Valkey. Circuit breakers prevent cascade failures by temporarily
blocking requests to failing services.

States:
    CLOSED -> OPEN -> HALF_OPEN -> CLOSED

Usage:
    from core.circuit_breaker import get_circuit_breaker, CircuitOpenError

    breaker = get_circuit_breaker("database")

    if not breaker.allow_request():
        raise CircuitOpenError("Database circuit is open")

    try:
        result = do_database_operation()
        breaker.record_success()
    except Exception:
        breaker.record_failure()
        raise
"""

import logging
import os
import threading
import time
from dataclasses import dataclass
from enum import Enum
from typing import Optional

logger = logging.getLogger(__name__)


class CircuitState(Enum):
    """Circuit breaker states."""

    CLOSED = "closed"  # Normal operation, requests allowed
    OPEN = "open"  # Failing, requests blocked
    HALF_OPEN = "half_open"  # Testing if service recovered


@dataclass
class CircuitBreakerConfig:
    """Configuration for circuit breakers."""

    # Number of failures before opening the circuit
    failure_threshold: int = int(os.getenv("CIRCUIT_FAILURE_THRESHOLD", "5"))

    # Seconds to wait before transitioning from OPEN to HALF_OPEN
    recovery_timeout: int = int(os.getenv("CIRCUIT_RECOVERY_TIMEOUT", "30"))

    # Number of successes in HALF_OPEN before closing the circuit
    success_threshold: int = int(os.getenv("CIRCUIT_SUCCESS_THRESHOLD", "3"))

    # Time window in seconds for counting failures
    failure_window: int = int(os.getenv("CIRCUIT_FAILURE_WINDOW", "60"))


class CircuitOpenError(Exception):
    """Raised when a circuit breaker is open."""

    def __init__(self, name: str, retry_after: Optional[int] = None):
        self.name = name
        self.retry_after = retry_after
        message = f"Circuit breaker '{name}' is open"
        if retry_after:
            message += f", retry after {retry_after}s"
        super().__init__(message)


class InMemoryCircuitBreaker:
    """In-memory circuit breaker implementation.

    Used when Valkey is not available or for single-worker deployments.
    """

    def __init__(self, name: str, config: Optional[CircuitBreakerConfig] = None):
        """Initialize the circuit breaker.

        Args:
            name: Unique name for this circuit breaker.
            config: Configuration options.
        """
        self._name = name
        self._config = config or CircuitBreakerConfig()
        self._state = CircuitState.CLOSED
        self._failure_count = 0
        self._success_count = 0
        self._last_failure_time: float = 0
        self._opened_at: float = 0
        self._lock = threading.Lock()

    @property
    def name(self) -> str:
        """Get the circuit breaker name."""
        return self._name

    @property
    def state(self) -> CircuitState:
        """Get the current state, potentially transitioning from OPEN to HALF_OPEN."""
        with self._lock:
            if self._state == CircuitState.OPEN:
                # Check if recovery timeout has elapsed
                if time.time() - self._opened_at >= self._config.recovery_timeout:
                    self._state = CircuitState.HALF_OPEN
                    self._success_count = 0
                    logger.info(f"Circuit '{self._name}' transitioning to HALF_OPEN")
            return self._state

    def allow_request(self) -> bool:
        """Check if a request should be allowed.

        Returns:
            True if the request is allowed, False if the circuit is open.
        """
        current_state = self.state

        if current_state == CircuitState.CLOSED:
            return True
        elif current_state == CircuitState.HALF_OPEN:
            # Allow limited requests in half-open state
            return True
        else:
            # OPEN state - block requests
            return False

    def record_success(self) -> None:
        """Record a successful operation."""
        with self._lock:
            if self._state == CircuitState.HALF_OPEN:
                self._success_count += 1
                if self._success_count >= self._config.success_threshold:
                    self._state = CircuitState.CLOSED
                    self._failure_count = 0
                    self._success_count = 0
                    logger.info(f"Circuit '{self._name}' closed after successful recovery")
            elif self._state == CircuitState.CLOSED:
                # Reset failure count on success
                self._failure_count = 0

    def record_failure(self) -> None:
        """Record a failed operation."""
        now = time.time()

        with self._lock:
            # Reset failure count if outside failure window
            if now - self._last_failure_time > self._config.failure_window:
                self._failure_count = 0

            self._failure_count += 1
            self._last_failure_time = now

            if self._state == CircuitState.CLOSED:
                if self._failure_count >= self._config.failure_threshold:
                    self._state = CircuitState.OPEN
                    self._opened_at = now
                    logger.warning(
                        f"Circuit '{self._name}' opened after {self._failure_count} failures"
                    )
            elif self._state == CircuitState.HALF_OPEN:
                # Any failure in half-open state reopens the circuit
                self._state = CircuitState.OPEN
                self._opened_at = now
                logger.warning(f"Circuit '{self._name}' reopened after failure in HALF_OPEN")

    def get_status(self) -> dict:
        """Get the current status of the circuit breaker.

        Returns:
            Dictionary with status information.
        """
        current_state = self.state
        retry_after = None

        if current_state == CircuitState.OPEN:
            elapsed = time.time() - self._opened_at
            retry_after = max(0, int(self._config.recovery_timeout - elapsed))

        return {
            "name": self._name,
            "state": current_state.value,
            "failure_count": self._failure_count,
            "success_count": self._success_count,
            "retry_after": retry_after,
            "config": {
                "failure_threshold": self._config.failure_threshold,
                "recovery_timeout": self._config.recovery_timeout,
                "success_threshold": self._config.success_threshold,
            },
        }

    def reset(self) -> None:
        """Manually reset the circuit breaker to closed state."""
        with self._lock:
            self._state = CircuitState.CLOSED
            self._failure_count = 0
            self._success_count = 0
            logger.info(f"Circuit '{self._name}' manually reset to CLOSED")


class ValkeyCircuitBreaker:
    """Distributed circuit breaker using Valkey for state storage.

    Allows circuit breaker state to be shared across multiple workers/instances.
    """

    KEY_PREFIX = "circuit:"

    def __init__(self, name: str, config: Optional[CircuitBreakerConfig] = None):
        """Initialize the circuit breaker.

        Args:
            name: Unique name for this circuit breaker.
            config: Configuration options.
        """
        self._name = name
        self._config = config or CircuitBreakerConfig()
        self._key = f"{self.KEY_PREFIX}{name}"

    @property
    def name(self) -> str:
        """Get the circuit breaker name."""
        return self._name

    def _get_client(self):
        """Get the Valkey client."""
        from core.valkey_client import get_valkey_client
        return get_valkey_client()

    @property
    def state(self) -> CircuitState:
        """Get the current state from Valkey."""
        client = self._get_client()
        if not client.is_available():
            return CircuitState.CLOSED  # Fail open if Valkey unavailable

        data = client.hgetall(self._key)
        if not data:
            return CircuitState.CLOSED

        state_str = data.get("state", "closed")
        current_state = CircuitState(state_str)

        # Check for automatic state transitions
        if current_state == CircuitState.OPEN:
            opened_at = float(data.get("opened_at", 0))
            if time.time() - opened_at >= self._config.recovery_timeout:
                self._transition_to(CircuitState.HALF_OPEN)
                return CircuitState.HALF_OPEN

        return current_state

    def _transition_to(self, new_state: CircuitState) -> None:
        """Transition to a new state."""
        client = self._get_client()
        if not client.is_available():
            return

        mapping = {"state": new_state.value}
        if new_state == CircuitState.OPEN:
            mapping["opened_at"] = str(time.time())
            mapping["successes"] = "0"
        elif new_state == CircuitState.HALF_OPEN:
            mapping["successes"] = "0"
        elif new_state == CircuitState.CLOSED:
            mapping["failures"] = "0"
            mapping["successes"] = "0"

        client.hset(self._key, mapping=mapping)
        # Set TTL to prevent stale data (2x recovery timeout)
        client.expire(self._key, self._config.recovery_timeout * 2)

        logger.info(f"Circuit '{self._name}' transitioned to {new_state.value}")

    def allow_request(self) -> bool:
        """Check if a request should be allowed."""
        current_state = self.state
        return current_state != CircuitState.OPEN

    def record_success(self) -> None:
        """Record a successful operation."""
        client = self._get_client()
        if not client.is_available():
            return

        current_state = self.state

        if current_state == CircuitState.HALF_OPEN:
            successes = client.hincrby(self._key, "successes", 1)
            if successes >= self._config.success_threshold:
                self._transition_to(CircuitState.CLOSED)
        elif current_state == CircuitState.CLOSED:
            # Reset failure count on success
            client.hset(self._key, "failures", "0")

    def record_failure(self) -> None:
        """Record a failed operation."""
        client = self._get_client()
        if not client.is_available():
            return

        current_state = self.state

        if current_state == CircuitState.CLOSED:
            failures = client.hincrby(self._key, "failures", 1)
            if failures >= self._config.failure_threshold:
                self._transition_to(CircuitState.OPEN)
        elif current_state == CircuitState.HALF_OPEN:
            # Any failure in half-open reopens the circuit
            self._transition_to(CircuitState.OPEN)

    def get_status(self) -> dict:
        """Get the current status of the circuit breaker."""
        client = self._get_client()
        current_state = self.state
        retry_after = None

        data = {}
        if client.is_available():
            data = client.hgetall(self._key)

        if current_state == CircuitState.OPEN:
            opened_at = float(data.get("opened_at", time.time()))
            elapsed = time.time() - opened_at
            retry_after = max(0, int(self._config.recovery_timeout - elapsed))

        return {
            "name": self._name,
            "state": current_state.value,
            "failure_count": int(data.get("failures", 0)),
            "success_count": int(data.get("successes", 0)),
            "retry_after": retry_after,
            "distributed": True,
            "config": {
                "failure_threshold": self._config.failure_threshold,
                "recovery_timeout": self._config.recovery_timeout,
                "success_threshold": self._config.success_threshold,
            },
        }

    def reset(self) -> None:
        """Manually reset the circuit breaker."""
        self._transition_to(CircuitState.CLOSED)
        logger.info(f"Circuit '{self._name}' manually reset to CLOSED")


# Circuit breaker registry
_circuit_breakers: dict[str, InMemoryCircuitBreaker | ValkeyCircuitBreaker] = {}
_circuit_lock = threading.Lock()


def get_circuit_breaker(
    name: str,
    config: Optional[CircuitBreakerConfig] = None,
    use_valkey: Optional[bool] = None,
) -> InMemoryCircuitBreaker | ValkeyCircuitBreaker:
    """Get or create a circuit breaker.

    Args:
        name: Unique name for the circuit breaker (e.g., "database", "s3").
        config: Configuration options.
        use_valkey: Whether to use Valkey for distributed state.
            If None, uses VALKEY_CIRCUIT_BREAKER_ENABLED setting.

    Returns:
        A circuit breaker instance.
    """
    global _circuit_breakers

    # Determine whether to use Valkey
    if use_valkey is None:
        from config.settings import get_valkey_config
        valkey_config = get_valkey_config()
        use_valkey = valkey_config.enabled and valkey_config.circuit_breaker_enabled

    # Check if Valkey is actually available
    if use_valkey:
        from core.valkey_client import get_valkey_client
        client = get_valkey_client()
        if not client.is_available():
            logger.warning(
                f"Valkey not available for circuit breaker '{name}', using in-memory"
            )
            use_valkey = False

    # Create unique key for registry
    registry_key = f"{name}:{'valkey' if use_valkey else 'memory'}"

    if registry_key not in _circuit_breakers:
        with _circuit_lock:
            if registry_key not in _circuit_breakers:
                if use_valkey:
                    _circuit_breakers[registry_key] = ValkeyCircuitBreaker(name, config)
                else:
                    _circuit_breakers[registry_key] = InMemoryCircuitBreaker(name, config)
                logger.debug(
                    f"Created circuit breaker '{name}' "
                    f"(distributed={use_valkey})"
                )

    return _circuit_breakers[registry_key]


def get_all_circuit_statuses() -> dict[str, dict]:
    """Get status of all registered circuit breakers.

    Returns:
        Dictionary mapping circuit names to their status.
    """
    return {
        key: breaker.get_status()
        for key, breaker in _circuit_breakers.items()
    }


def reset_all_circuits() -> None:
    """Reset all circuit breakers to closed state."""
    for breaker in _circuit_breakers.values():
        breaker.reset()

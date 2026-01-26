"""Valkey (Redis-compatible) client manager for distributed state.

This module provides a connection-pooled Valkey client for distributed
state management including rate limiting, session storage, caching,
and circuit breakers.

Valkey is a Linux Foundation project that is protocol-compatible with Redis.
This module uses the redis-py library which works directly with Valkey.

Usage:
    from core.valkey_client import get_valkey_client

    client = get_valkey_client()
    if client.is_available():
        client.set("key", "value", ex=300)  # 5 minute TTL
        value = client.get("key")
"""

from __future__ import annotations

import logging
import os
import threading
from typing import TYPE_CHECKING, Any, Optional

if TYPE_CHECKING:
    import redis

logger = logging.getLogger(__name__)

# Import redis (works with Valkey due to protocol compatibility)
try:
    import redis
    from redis.exceptions import ConnectionError as RedisConnectionError
    from redis.exceptions import RedisError, TimeoutError as RedisTimeoutError

    REDIS_AVAILABLE = True
except ImportError:
    REDIS_AVAILABLE = False
    redis = None  # type: ignore
    RedisConnectionError = Exception  # type: ignore
    RedisError = Exception  # type: ignore
    RedisTimeoutError = Exception  # type: ignore


class ValkeyClient:
    """Valkey client with connection pooling and health checks.

    This class wraps the redis-py client to work with Valkey.
    It provides connection pooling, automatic reconnection, and
    graceful degradation when Valkey is unavailable.
    """

    def __init__(
        self,
        host: str = "localhost",
        port: int = 6379,
        db: int = 0,
        password: Optional[str] = None,
        max_connections: int = 20,
        socket_timeout: float = 5.0,
        socket_connect_timeout: float = 5.0,
        retry_on_timeout: bool = True,
    ):
        """Initialize the Valkey client.

        Args:
            host: Valkey server hostname.
            port: Valkey server port.
            db: Database number (0-15).
            password: Authentication password (optional).
            max_connections: Maximum connections in the pool.
            socket_timeout: Timeout for socket operations.
            socket_connect_timeout: Timeout for socket connection.
            retry_on_timeout: Whether to retry on timeout errors.
        """
        self._host = host
        self._port = port
        self._db = db
        self._password = password
        self._max_connections = max_connections
        self._socket_timeout = socket_timeout
        self._socket_connect_timeout = socket_connect_timeout
        self._retry_on_timeout = retry_on_timeout

        self._pool: Optional[redis.ConnectionPool] = None
        self._client: Optional[redis.Redis] = None
        self._lock = threading.Lock()
        self._available: Optional[bool] = None
        self._last_check: float = 0

    def _init_pool(self) -> None:
        """Initialize the connection pool lazily."""
        if not REDIS_AVAILABLE:
            logger.warning("redis-py not installed, Valkey features disabled")
            return

        if self._pool is not None:
            return

        with self._lock:
            if self._pool is not None:
                return

            try:
                self._pool = redis.ConnectionPool(
                    host=self._host,
                    port=self._port,
                    db=self._db,
                    password=self._password,
                    max_connections=self._max_connections,
                    socket_timeout=self._socket_timeout,
                    socket_connect_timeout=self._socket_connect_timeout,
                    retry_on_timeout=self._retry_on_timeout,
                    decode_responses=True,  # Return strings instead of bytes
                )
                self._client = redis.Redis(connection_pool=self._pool)
                logger.info(
                    f"Valkey connection pool initialized "
                    f"(host={self._host}, port={self._port}, max_connections={self._max_connections})"
                )
            except Exception as e:
                logger.error(f"Failed to initialize Valkey pool: {e}")
                self._pool = None
                self._client = None

    @property
    def client(self) -> Optional["redis.Redis"]:
        """Get the Redis client instance.

        Returns:
            Redis client or None if not available.
        """
        if not REDIS_AVAILABLE:
            return None

        self._init_pool()
        return self._client

    def is_available(self) -> bool:
        """Check if Valkey is available and responsive.

        Returns:
            True if Valkey is available, False otherwise.
        """
        if not REDIS_AVAILABLE:
            return False

        self._init_pool()

        if self._client is None:
            return False

        try:
            return self._client.ping()
        except (RedisConnectionError, RedisTimeoutError, RedisError) as e:
            logger.debug(f"Valkey not available: {e}")
            return False

    def health_check(self) -> dict:
        """Perform a health check on Valkey.

        Returns:
            Dictionary with health status and info.
        """
        if not REDIS_AVAILABLE:
            return {
                "healthy": False,
                "error": "redis-py not installed",
                "available": False,
            }

        self._init_pool()

        if self._client is None:
            return {
                "healthy": False,
                "error": "Client not initialized",
                "available": False,
            }

        try:
            # Ping to check connectivity
            self._client.ping()

            # Get server info
            info = self._client.info("memory")
            server_info = self._client.info("server")

            return {
                "healthy": True,
                "available": True,
                "host": self._host,
                "port": self._port,
                "version": server_info.get("redis_version", "unknown"),
                "memory_used": info.get("used_memory_human", "unknown"),
                "memory_peak": info.get("used_memory_peak_human", "unknown"),
                "connected_clients": self._client.info("clients").get(
                    "connected_clients", 0
                ),
            }
        except (RedisConnectionError, RedisTimeoutError, RedisError) as e:
            return {
                "healthy": False,
                "available": False,
                "error": str(e),
            }

    # Proxy methods to the underlying client for common operations

    def get(self, key: str) -> Optional[str]:
        """Get a value by key."""
        if self._client is None:
            return None
        try:
            return self._client.get(key)
        except RedisError as e:
            logger.warning(f"Valkey get error: {e}")
            return None

    def set(
        self,
        key: str,
        value: Any,
        ex: Optional[int] = None,
        px: Optional[int] = None,
        nx: bool = False,
        xx: bool = False,
    ) -> bool:
        """Set a value with optional expiration.

        Args:
            key: Key name.
            value: Value to store.
            ex: Expiration in seconds.
            px: Expiration in milliseconds.
            nx: Only set if key doesn't exist.
            xx: Only set if key exists.

        Returns:
            True if set successfully, False otherwise.
        """
        if self._client is None:
            return False
        try:
            return bool(self._client.set(key, value, ex=ex, px=px, nx=nx, xx=xx))
        except RedisError as e:
            logger.warning(f"Valkey set error: {e}")
            return False

    def delete(self, *keys: str) -> int:
        """Delete one or more keys.

        Returns:
            Number of keys deleted.
        """
        if self._client is None:
            return 0
        try:
            return self._client.delete(*keys)
        except RedisError as e:
            logger.warning(f"Valkey delete error: {e}")
            return 0

    def exists(self, *keys: str) -> int:
        """Check if keys exist.

        Returns:
            Number of keys that exist.
        """
        if self._client is None:
            return 0
        try:
            return self._client.exists(*keys)
        except RedisError as e:
            logger.warning(f"Valkey exists error: {e}")
            return 0

    def expire(self, key: str, seconds: int) -> bool:
        """Set expiration on a key.

        Returns:
            True if expiration was set, False otherwise.
        """
        if self._client is None:
            return False
        try:
            return bool(self._client.expire(key, seconds))
        except RedisError as e:
            logger.warning(f"Valkey expire error: {e}")
            return False

    def incr(self, key: str, amount: int = 1) -> Optional[int]:
        """Increment a key's value.

        Returns:
            New value or None on error.
        """
        if self._client is None:
            return None
        try:
            return self._client.incr(key, amount)
        except RedisError as e:
            logger.warning(f"Valkey incr error: {e}")
            return None

    def hset(self, name: str, key: Optional[str] = None, value: Optional[str] = None, mapping: Optional[dict] = None) -> int:
        """Set hash field(s).

        Returns:
            Number of fields added.
        """
        if self._client is None:
            return 0
        try:
            return self._client.hset(name, key=key, value=value, mapping=mapping)
        except RedisError as e:
            logger.warning(f"Valkey hset error: {e}")
            return 0

    def hget(self, name: str, key: str) -> Optional[str]:
        """Get a hash field value."""
        if self._client is None:
            return None
        try:
            return self._client.hget(name, key)
        except RedisError as e:
            logger.warning(f"Valkey hget error: {e}")
            return None

    def hgetall(self, name: str) -> dict:
        """Get all hash fields and values."""
        if self._client is None:
            return {}
        try:
            return self._client.hgetall(name)
        except RedisError as e:
            logger.warning(f"Valkey hgetall error: {e}")
            return {}

    def hincrby(self, name: str, key: str, amount: int = 1) -> int:
        """Increment a hash field value."""
        if self._client is None:
            return 0
        try:
            return self._client.hincrby(name, key, amount)
        except RedisError as e:
            logger.warning(f"Valkey hincrby error: {e}")
            return 0

    def zadd(self, name: str, mapping: dict, nx: bool = False, xx: bool = False) -> int:
        """Add members to a sorted set."""
        if self._client is None:
            return 0
        try:
            return self._client.zadd(name, mapping, nx=nx, xx=xx)
        except RedisError as e:
            logger.warning(f"Valkey zadd error: {e}")
            return 0

    def zcard(self, name: str) -> int:
        """Get the number of members in a sorted set."""
        if self._client is None:
            return 0
        try:
            return self._client.zcard(name)
        except RedisError as e:
            logger.warning(f"Valkey zcard error: {e}")
            return 0

    def zremrangebyscore(self, name: str, min_score: float, max_score: float) -> int:
        """Remove members by score range."""
        if self._client is None:
            return 0
        try:
            return self._client.zremrangebyscore(name, min_score, max_score)
        except RedisError as e:
            logger.warning(f"Valkey zremrangebyscore error: {e}")
            return 0

    def zrange(self, name: str, start: int, end: int, withscores: bool = False) -> list:
        """Get range of members from sorted set."""
        if self._client is None:
            return []
        try:
            return self._client.zrange(name, start, end, withscores=withscores)
        except RedisError as e:
            logger.warning(f"Valkey zrange error: {e}")
            return []

    def eval(self, script: str, numkeys: int, *keys_and_args) -> Any:
        """Execute a Lua script."""
        if self._client is None:
            return None
        try:
            return self._client.eval(script, numkeys, *keys_and_args)
        except RedisError as e:
            logger.warning(f"Valkey eval error: {e}")
            return None

    def register_script(self, script: str):
        """Register a Lua script for efficient execution."""
        if self._client is None:
            return None
        try:
            return self._client.register_script(script)
        except RedisError as e:
            logger.warning(f"Valkey register_script error: {e}")
            return None

    def close(self) -> None:
        """Close the connection pool."""
        with self._lock:
            if self._pool:
                try:
                    self._pool.disconnect()
                    logger.info("Valkey connection pool closed")
                except Exception as e:
                    logger.warning(f"Error closing Valkey pool: {e}")
                self._pool = None
                self._client = None


# Global client instance
_valkey_client: Optional[ValkeyClient] = None
_valkey_lock = threading.Lock()


def get_valkey_client() -> ValkeyClient:
    """Get or create the global Valkey client.

    Configuration is read from environment variables:
    - VALKEY_HOST: Server hostname (default: localhost)
    - VALKEY_PORT: Server port (default: 6379)
    - VALKEY_DB: Database number (default: 0)
    - VALKEY_PASSWORD: Authentication password (optional)
    - VALKEY_MAX_CONNECTIONS: Max pool connections (default: 20)

    Returns:
        The global ValkeyClient instance.
    """
    global _valkey_client

    if _valkey_client is None:
        with _valkey_lock:
            if _valkey_client is None:
                _valkey_client = ValkeyClient(
                    host=os.getenv("VALKEY_HOST", "localhost"),
                    port=int(os.getenv("VALKEY_PORT", "6379")),
                    db=int(os.getenv("VALKEY_DB", "0")),
                    password=os.getenv("VALKEY_PASSWORD") or None,
                    max_connections=int(os.getenv("VALKEY_MAX_CONNECTIONS", "20")),
                )

    return _valkey_client


def close_valkey_client() -> None:
    """Close the global Valkey client.

    Call this during application shutdown.
    """
    global _valkey_client

    with _valkey_lock:
        if _valkey_client:
            _valkey_client.close()
            _valkey_client = None

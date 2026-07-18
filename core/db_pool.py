"""PostgreSQL connection pool manager for improved scalability.

This module provides thread-safe connection pooling for PostgreSQL databases,
eliminating the overhead of creating new connections for each query.

The pool manager supports two separate pools:
- App DB (Supabase): For application data (config, auth, BI, gists, etc.)
- Catalog DB: For Iceberg catalog metadata

Usage:
    from core.db_pool import get_pool_manager

    pool = get_pool_manager()
    with pool.app_db_cursor() as cursor:
        cursor.execute("SELECT * FROM users")
        results = cursor.fetchall()
"""

import logging
import os
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Generator, Optional

import psycopg2
from psycopg2.extras import RealDictCursor
from psycopg2.pool import ThreadedConnectionPool

logger = logging.getLogger(__name__)


@dataclass
class PoolConfig:
    """Configuration for connection pools."""

    # Minimum connections to keep open
    min_connections: int = int(os.getenv("DB_POOL_MIN", "2"))

    # Maximum connections allowed
    max_connections: int = int(os.getenv("DB_POOL_MAX", "10"))

    # Connection acquisition timeout in seconds
    acquisition_timeout: float = float(os.getenv("DB_POOL_TIMEOUT", "30.0"))

    # Health check interval in seconds
    health_check_interval: float = float(os.getenv("DB_POOL_HEALTH_INTERVAL", "60.0"))


class PoolExhaustedError(Exception):
    """Raised when the connection pool is exhausted and timeout is reached."""



class ConnectionPoolManager:
    """Thread-safe PostgreSQL connection pool manager.

    Manages separate connection pools for App DB and Catalog DB.
    Uses psycopg2's ThreadedConnectionPool for thread safety.
    """

    def __init__(self, config: Optional[PoolConfig] = None):
        """Initialize the pool manager.

        Args:
            config: Pool configuration. If None, uses defaults from environment.
        """
        self._config = config or PoolConfig()
        self._app_db_pool: Optional[ThreadedConnectionPool] = None
        self._catalog_db_pool: Optional[ThreadedConnectionPool] = None
        self._lock = threading.Lock()
        self._app_db_uri: Optional[str] = None
        self._catalog_db_uri: Optional[str] = None
        self._last_health_check: float = 0
        self._pool_stats = {
            "app_db": {"acquired": 0, "released": 0, "errors": 0},
            "catalog_db": {"acquired": 0, "released": 0, "errors": 0},
        }

    def _build_app_db_uri(self) -> str:
        """Build the App DB (Supabase) connection URI.

        APP_DB_SEARCH_PATH (e.g. "compute,public") scopes every pooled
        connection's schema resolution — how the catalyst-compute deployable
        owns the compute schema without qualifying each query.
        """
        host = os.getenv("APP_DB_HOST", os.getenv("SUPABASE_DB_HOST", "localhost"))
        port = os.getenv("APP_DB_PORT", os.getenv("SUPABASE_DB_PORT", "5433"))
        database = os.getenv("APP_DB_DATABASE", "supabase")
        user = os.getenv("APP_DB_USER", "supabase")
        password = os.getenv("APP_DB_PASSWORD", os.getenv("SUPABASE_DB_PASSWORD", ""))
        uri = f"postgresql://{user}:{password}@{host}:{port}/{database}"
        search_path = os.getenv("APP_DB_SEARCH_PATH", "").strip()
        if search_path:
            uri += f"?options=-csearch_path%3D{search_path}"
        return uri

    def _build_catalog_db_uri(self) -> str:
        """Build the Catalog DB connection URI."""
        host = os.getenv("CATALOG_PG_HOST", "localhost")
        port = os.getenv("CATALOG_PG_PORT", "5432")
        database = os.getenv("CATALOG_PG_DATABASE", "iceberg_catalog")
        user = os.getenv("CATALOG_PG_USER", "catalyst")
        password = os.getenv("CATALOG_PG_PASSWORD", "")
        return f"postgresql://{user}:{password}@{host}:{port}/{database}"

    def _init_app_db_pool(self) -> None:
        """Initialize the App DB connection pool."""
        if self._app_db_pool is not None:
            return

        with self._lock:
            if self._app_db_pool is not None:
                return

            self._app_db_uri = self._build_app_db_uri()
            try:
                self._app_db_pool = ThreadedConnectionPool(
                    minconn=self._config.min_connections,
                    maxconn=self._config.max_connections,
                    dsn=self._app_db_uri,
                )
                logger.info(
                    f"App DB connection pool initialized "
                    f"(min={self._config.min_connections}, max={self._config.max_connections})"
                )
            except Exception as e:
                logger.error(f"Failed to initialize App DB pool: {e}")
                raise

    def _init_catalog_db_pool(self) -> None:
        """Initialize the Catalog DB connection pool."""
        if self._catalog_db_pool is not None:
            return

        with self._lock:
            if self._catalog_db_pool is not None:
                return

            self._catalog_db_uri = self._build_catalog_db_uri()
            try:
                self._catalog_db_pool = ThreadedConnectionPool(
                    minconn=self._config.min_connections,
                    maxconn=self._config.max_connections,
                    dsn=self._catalog_db_uri,
                )
                logger.info(
                    f"Catalog DB connection pool initialized "
                    f"(min={self._config.min_connections}, max={self._config.max_connections})"
                )
            except Exception as e:
                logger.error(f"Failed to initialize Catalog DB pool: {e}")
                raise

    def _get_connection(
        self, pool: ThreadedConnectionPool, pool_name: str
    ) -> psycopg2.extensions.connection:
        """Get a connection from the specified pool with timeout.

        Args:
            pool: The connection pool to get a connection from.
            pool_name: Name of the pool for logging.

        Returns:
            A database connection.

        Raises:
            PoolExhaustedError: If no connection available within timeout.
        """
        start_time = time.time()
        last_error = None

        while time.time() - start_time < self._config.acquisition_timeout:
            try:
                conn = pool.getconn()
                if conn:
                    # Test connection health
                    if self._is_connection_healthy(conn):
                        self._pool_stats[pool_name]["acquired"] += 1
                        return conn
                    else:
                        # Connection is stale, close and retry
                        logger.warning(f"Stale connection detected in {pool_name} pool")
                        try:
                            pool.putconn(conn, close=True)
                        except Exception:
                            pass
            except psycopg2.pool.PoolError as e:
                last_error = e
                # Pool exhausted, wait briefly and retry
                time.sleep(0.1)
            except Exception as e:
                last_error = e
                logger.warning(f"Error getting connection from {pool_name}: {e}")
                time.sleep(0.1)

        self._pool_stats[pool_name]["errors"] += 1
        raise PoolExhaustedError(
            f"Could not acquire connection from {pool_name} pool "
            f"within {self._config.acquisition_timeout}s. Last error: {last_error}"
        )

    def _is_connection_healthy(self, conn: psycopg2.extensions.connection) -> bool:
        """Check if a connection is healthy.

        Args:
            conn: Connection to check.

        Returns:
            True if connection is healthy, False otherwise.
        """
        try:
            # Check connection status
            if conn.closed:
                return False

            # Quick query to verify connection
            with conn.cursor() as cursor:
                cursor.execute("SELECT 1")
                cursor.fetchone()
            return True
        except Exception:
            return False

    def _return_connection(
        self,
        pool: ThreadedConnectionPool,
        conn: psycopg2.extensions.connection,
        pool_name: str,
        close: bool = False,
    ) -> None:
        """Return a connection to the pool.

        Args:
            pool: The connection pool.
            conn: Connection to return.
            pool_name: Name of the pool for logging.
            close: If True, close the connection instead of returning it.
        """
        try:
            if conn and not conn.closed:
                pool.putconn(conn, close=close)
                self._pool_stats[pool_name]["released"] += 1
        except Exception as e:
            logger.warning(f"Error returning connection to {pool_name}: {e}")

    @contextmanager
    def app_db_cursor(self) -> Generator[RealDictCursor, None, None]:
        """Get a cursor from the App DB pool.

        Yields:
            RealDictCursor: A cursor that returns rows as dictionaries.

        Example:
            with pool_manager.app_db_cursor() as cursor:
                cursor.execute("SELECT * FROM users WHERE id = %s", (user_id,))
                user = cursor.fetchone()
        """
        self._init_app_db_pool()
        conn = None
        should_close = False

        try:
            conn = self._get_connection(self._app_db_pool, "app_db")
            cursor = conn.cursor(cursor_factory=RealDictCursor)
            yield cursor
            conn.commit()
        except Exception as e:
            if conn and not conn.closed:
                try:
                    conn.rollback()
                except Exception:
                    pass
            # Mark connection for closure on error
            should_close = True
            logger.error(f"App DB error: {e}")
            raise
        finally:
            if conn:
                self._return_connection(
                    self._app_db_pool, conn, "app_db", close=should_close
                )

    @contextmanager
    def catalog_db_cursor(self) -> Generator[RealDictCursor, None, None]:
        """Get a cursor from the Catalog DB pool.

        Yields:
            RealDictCursor: A cursor that returns rows as dictionaries.

        Example:
            with pool_manager.catalog_db_cursor() as cursor:
                cursor.execute("SELECT * FROM iceberg_tables")
                tables = cursor.fetchall()
        """
        self._init_catalog_db_pool()
        conn = None
        should_close = False

        try:
            conn = self._get_connection(self._catalog_db_pool, "catalog_db")
            cursor = conn.cursor(cursor_factory=RealDictCursor)
            yield cursor
            conn.commit()
        except Exception as e:
            if conn and not conn.closed:
                try:
                    conn.rollback()
                except Exception:
                    pass
            should_close = True
            logger.error(f"Catalog DB error: {e}")
            raise
        finally:
            if conn:
                self._return_connection(
                    self._catalog_db_pool, conn, "catalog_db", close=should_close
                )

    @contextmanager
    def app_db_connection(self) -> Generator[psycopg2.extensions.connection, None, None]:
        """Get a raw connection from the App DB pool.

        Use this when you need direct connection access (e.g., for copy operations).

        Yields:
            connection: A raw database connection.
        """
        self._init_app_db_pool()
        conn = None
        should_close = False

        try:
            conn = self._get_connection(self._app_db_pool, "app_db")
            yield conn
            conn.commit()
        except Exception as e:
            if conn and not conn.closed:
                try:
                    conn.rollback()
                except Exception:
                    pass
            should_close = True
            raise
        finally:
            if conn:
                self._return_connection(
                    self._app_db_pool, conn, "app_db", close=should_close
                )

    def health_check(self) -> dict:
        """Check health of all connection pools.

        Returns:
            Dictionary with health status for each pool.
        """
        result = {
            "app_db": {"healthy": False, "error": None},
            "catalog_db": {"healthy": False, "error": None},
        }

        # Check App DB
        try:
            self._init_app_db_pool()
            with self.app_db_cursor() as cursor:
                cursor.execute("SELECT 1")
                cursor.fetchone()
            result["app_db"]["healthy"] = True
        except Exception as e:
            result["app_db"]["error"] = str(e)

        # Check Catalog DB
        try:
            self._init_catalog_db_pool()
            with self.catalog_db_cursor() as cursor:
                cursor.execute("SELECT 1")
                cursor.fetchone()
            result["catalog_db"]["healthy"] = True
        except Exception as e:
            result["catalog_db"]["error"] = str(e)

        return result

    def get_stats(self) -> dict:
        """Get connection pool statistics.

        Returns:
            Dictionary with pool statistics.
        """
        return {
            "config": {
                "min_connections": self._config.min_connections,
                "max_connections": self._config.max_connections,
                "acquisition_timeout": self._config.acquisition_timeout,
            },
            "pools": {
                "app_db": {
                    "initialized": self._app_db_pool is not None,
                    "stats": self._pool_stats["app_db"],
                },
                "catalog_db": {
                    "initialized": self._catalog_db_pool is not None,
                    "stats": self._pool_stats["catalog_db"],
                },
            },
        }

    def close_all(self) -> None:
        """Close all connection pools.

        Call this during application shutdown.
        """
        with self._lock:
            if self._app_db_pool:
                try:
                    self._app_db_pool.closeall()
                    logger.info("App DB connection pool closed")
                except Exception as e:
                    logger.warning(f"Error closing App DB pool: {e}")
                self._app_db_pool = None

            if self._catalog_db_pool:
                try:
                    self._catalog_db_pool.closeall()
                    logger.info("Catalog DB connection pool closed")
                except Exception as e:
                    logger.warning(f"Error closing Catalog DB pool: {e}")
                self._catalog_db_pool = None


# Global pool manager instance
_pool_manager: Optional[ConnectionPoolManager] = None
_pool_manager_lock = threading.Lock()


def get_pool_manager() -> ConnectionPoolManager:
    """Get or create the global connection pool manager.

    Returns:
        The global ConnectionPoolManager instance.
    """
    global _pool_manager

    if _pool_manager is None:
        with _pool_manager_lock:
            if _pool_manager is None:
                _pool_manager = ConnectionPoolManager()

    return _pool_manager


def close_pool_manager() -> None:
    """Close the global connection pool manager.

    Call this during application shutdown.
    """
    global _pool_manager

    with _pool_manager_lock:
        if _pool_manager:
            _pool_manager.close_all()
            _pool_manager = None

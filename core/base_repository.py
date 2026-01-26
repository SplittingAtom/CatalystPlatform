"""Base repository class with shared database connection management.

This module provides a base class that all repository classes should inherit from.
It eliminates code duplication by providing a shared `_get_cursor()` context manager
for database connection handling with automatic commit/rollback and connection cleanup.

Supports two connection modes:
- Pooled (default): Uses ConnectionPoolManager for efficient connection reuse
- Direct: Creates new connections per query (legacy behavior)
"""

import logging
import os
from contextlib import contextmanager
from typing import Generator, Literal

import psycopg2
from psycopg2.extras import RealDictCursor

logger = logging.getLogger(__name__)

# Pool type for repositories
PoolType = Literal["app_db", "catalog_db"]


class BaseRepository:
    """Base repository with shared database connection management.

    All repository classes should inherit from this base class to get
    consistent database connection handling with:
    - Connection pooling for improved performance (default)
    - Automatic connection management
    - Transaction commit on success
    - Transaction rollback on error
    - Connection cleanup/return in finally block
    - Consistent error logging

    Example:
        class MyRepository(BaseRepository):
            def get_item(self, item_id: str) -> dict:
                with self._get_cursor() as cursor:
                    cursor.execute("SELECT * FROM items WHERE id = %s", (item_id,))
                    return cursor.fetchone()
    """

    def __init__(
        self,
        connection_string: str,
        use_pool: bool = True,
        pool_type: PoolType = "app_db",
    ):
        """Initialize the repository with a PostgreSQL connection string.

        Args:
            connection_string: PostgreSQL connection string
                (e.g., postgresql://user:pass@host:port/db)
            use_pool: If True (default), use connection pooling for better
                performance. If False, create new connections per query.
            pool_type: Which connection pool to use ("app_db" or "catalog_db").
                Defaults to "app_db" for application data.
        """
        self._connection_string = connection_string
        self._use_pool = use_pool and os.getenv("DB_POOL_ENABLED", "true").lower() == "true"
        self._pool_type: PoolType = pool_type
        self._logger = logging.getLogger(self.__class__.__name__)

    def health_check(self) -> bool:
        """Check if database is accessible.

        Returns:
            True if database connection is successful, False otherwise
        """
        try:
            with self._get_cursor() as cursor:
                cursor.execute("SELECT 1")
                return True
        except Exception:
            return False

    @contextmanager
    def _get_cursor(self) -> Generator[RealDictCursor, None, None]:
        """Get a database cursor with automatic connection management.

        This context manager handles:
        - Getting a connection from pool (or creating new if pooling disabled)
        - Providing a cursor with RealDictCursor for dict-like row access
        - Committing the transaction on successful completion
        - Rolling back on any exception
        - Returning connection to pool (or closing if pooling disabled)

        Yields:
            RealDictCursor: A cursor that returns rows as dictionaries

        Raises:
            Exception: Re-raises any database errors after logging and rollback
        """
        if self._use_pool:
            with self._get_cursor_pooled() as cursor:
                yield cursor
        else:
            with self._get_cursor_direct() as cursor:
                yield cursor

    @contextmanager
    def _get_cursor_pooled(self) -> Generator[RealDictCursor, None, None]:
        """Get a cursor using connection pooling.

        Yields:
            RealDictCursor: A cursor that returns rows as dictionaries
        """
        from core.db_pool import get_pool_manager

        pool_manager = get_pool_manager()

        if self._pool_type == "catalog_db":
            with pool_manager.catalog_db_cursor() as cursor:
                yield cursor
        else:
            with pool_manager.app_db_cursor() as cursor:
                yield cursor

    @contextmanager
    def _get_cursor_direct(self) -> Generator[RealDictCursor, None, None]:
        """Get a cursor using direct connection (legacy behavior).

        Yields:
            RealDictCursor: A cursor that returns rows as dictionaries
        """
        conn = None
        try:
            conn = psycopg2.connect(self._connection_string)
            cursor = conn.cursor(cursor_factory=RealDictCursor)
            yield cursor
            conn.commit()
        except Exception as e:
            if conn:
                conn.rollback()
            self._logger.error(f"Database error: {e}")
            raise
        finally:
            if conn:
                conn.close()

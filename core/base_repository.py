"""Base repository class with shared database connection management.

This module provides a base class that all repository classes should inherit from.
It eliminates code duplication by providing a shared `_get_cursor()` context manager
for database connection handling with automatic commit/rollback and connection cleanup.
"""

import logging
from contextlib import contextmanager
from typing import Generator

import psycopg2
from psycopg2.extras import RealDictCursor

logger = logging.getLogger(__name__)


class BaseRepository:
    """Base repository with shared database connection management.

    All repository classes should inherit from this base class to get
    consistent database connection handling with:
    - Automatic connection management
    - Transaction commit on success
    - Transaction rollback on error
    - Connection cleanup in finally block
    - Consistent error logging

    Example:
        class MyRepository(BaseRepository):
            def get_item(self, item_id: str) -> dict:
                with self._get_cursor() as cursor:
                    cursor.execute("SELECT * FROM items WHERE id = %s", (item_id,))
                    return cursor.fetchone()
    """

    def __init__(self, connection_string: str):
        """Initialize the repository with a PostgreSQL connection string.

        Args:
            connection_string: PostgreSQL connection string
                (e.g., postgresql://user:pass@host:port/db)
        """
        self._connection_string = connection_string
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
        - Creating a new connection
        - Providing a cursor with RealDictCursor for dict-like row access
        - Committing the transaction on successful completion
        - Rolling back on any exception
        - Closing the connection in all cases

        Yields:
            RealDictCursor: A cursor that returns rows as dictionaries

        Raises:
            Exception: Re-raises any database errors after logging and rollback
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

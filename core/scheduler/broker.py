"""Dramatiq broker configuration using PostgreSQL.

This module provides a custom PostgreSQL-backed message broker for Dramatiq
that uses the dramatiq_queue table in the application database.
"""

import json
import logging
import os
import socket
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

import psycopg2
from psycopg2.extras import RealDictCursor

from config.settings import get_app_db_uri

logger = logging.getLogger(__name__)

# Global broker instance
_broker: Optional["PostgreSQLBroker"] = None


class PostgreSQLBroker:
    """Custom PostgreSQL-backed message broker for job execution.

    This broker stores messages in the dramatiq_queue table and provides
    methods to enqueue, dequeue, and manage job messages.
    """

    def __init__(self, connection_string: str):
        """Initialize the broker.

        Args:
            connection_string: PostgreSQL connection string
        """
        self._connection_string = connection_string
        self._worker_id = f"{socket.gethostname()}-{os.getpid()}"

    def _get_connection(self):
        """Get a database connection."""
        return psycopg2.connect(self._connection_string)

    def enqueue(
        self,
        queue_name: str,
        message_data: dict[str, Any],
        priority: int = 0,
        delay_seconds: int = 0,
    ) -> str:
        """Enqueue a message for processing.

        Args:
            queue_name: Name of the queue
            message_data: Message payload (must be JSON-serializable)
            priority: Higher priority messages are processed first
            delay_seconds: Delay before message becomes available

        Returns:
            The message ID
        """
        message_id = str(uuid.uuid4())
        scheduled_at = datetime.now(timezone.utc)

        if delay_seconds > 0:
            from datetime import timedelta
            scheduled_at += timedelta(seconds=delay_seconds)

        conn = self._get_connection()
        try:
            with conn.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO dramatiq_queue (
                        queue_name, message_id, message_data, status,
                        priority, scheduled_at
                    )
                    VALUES (%s, %s, %s, 'pending', %s, %s)
                    RETURNING id
                    """,
                    (
                        queue_name,
                        message_id,
                        json.dumps(message_data),
                        priority,
                        scheduled_at,
                    ),
                )
                conn.commit()
                logger.debug(f"Enqueued message {message_id} to queue {queue_name}")
                return message_id
        except Exception as e:
            conn.rollback()
            logger.error(f"Failed to enqueue message: {e}")
            raise
        finally:
            conn.close()

    def dequeue(self, queue_name: str, timeout: int = 5) -> Optional[dict[str, Any]]:
        """Dequeue a message for processing.

        Uses SELECT FOR UPDATE SKIP LOCKED for safe concurrent access.

        Args:
            queue_name: Name of the queue
            timeout: Not used, kept for API compatibility

        Returns:
            Message dict with id, message_id, and data, or None if no messages
        """
        conn = self._get_connection()
        try:
            with conn.cursor(cursor_factory=RealDictCursor) as cursor:
                # Atomically claim a pending message
                cursor.execute(
                    """
                    UPDATE dramatiq_queue
                    SET status = 'running', started_at = NOW(), worker_id = %s
                    WHERE id = (
                        SELECT id FROM dramatiq_queue
                        WHERE queue_name = %s
                          AND status = 'pending'
                          AND scheduled_at <= NOW()
                        ORDER BY priority DESC, scheduled_at ASC
                        LIMIT 1
                        FOR UPDATE SKIP LOCKED
                    )
                    RETURNING id, message_id, message_data, retries, max_retries
                    """,
                    (self._worker_id, queue_name),
                )
                row = cursor.fetchone()
                conn.commit()

                if row:
                    return {
                        "id": row["id"],
                        "message_id": str(row["message_id"]),
                        "data": row["message_data"],
                        "retries": row["retries"],
                        "max_retries": row["max_retries"],
                    }
                return None
        except Exception as e:
            conn.rollback()
            logger.error(f"Failed to dequeue message: {e}")
            raise
        finally:
            conn.close()

    def ack(self, queue_name: str, message_id: str, output: Optional[dict] = None) -> bool:
        """Acknowledge successful message processing.

        Args:
            queue_name: Name of the queue
            message_id: The message ID to acknowledge
            output: Optional output data from processing

        Returns:
            True if acknowledged, False if message not found
        """
        conn = self._get_connection()
        try:
            with conn.cursor() as cursor:
                cursor.execute(
                    """
                    UPDATE dramatiq_queue
                    SET status = 'completed', completed_at = NOW()
                    WHERE message_id = %s AND queue_name = %s
                    RETURNING id
                    """,
                    (message_id, queue_name),
                )
                result = cursor.fetchone()
                conn.commit()
                return result is not None
        except Exception as e:
            conn.rollback()
            logger.error(f"Failed to ack message {message_id}: {e}")
            raise
        finally:
            conn.close()

    def nack(
        self,
        queue_name: str,
        message_id: str,
        error_message: Optional[str] = None,
        requeue: bool = True,
    ) -> bool:
        """Negative acknowledge (reject) a message.

        Args:
            queue_name: Name of the queue
            message_id: The message ID to reject
            error_message: Error description
            requeue: Whether to requeue for retry (if retries remaining)

        Returns:
            True if processed, False if message not found
        """
        conn = self._get_connection()
        try:
            with conn.cursor(cursor_factory=RealDictCursor) as cursor:
                # Get current retry count
                cursor.execute(
                    """
                    SELECT retries, max_retries FROM dramatiq_queue
                    WHERE message_id = %s AND queue_name = %s
                    """,
                    (message_id, queue_name),
                )
                row = cursor.fetchone()
                if not row:
                    conn.commit()
                    return False

                retries = row["retries"]
                max_retries = row["max_retries"]

                if requeue and retries < max_retries:
                    # Increment retry count and requeue
                    cursor.execute(
                        """
                        UPDATE dramatiq_queue
                        SET status = 'pending',
                            retries = retries + 1,
                            error_message = %s,
                            started_at = NULL,
                            worker_id = NULL,
                            scheduled_at = NOW() + INTERVAL '1 second' * POWER(2, retries + 1)
                        WHERE message_id = %s AND queue_name = %s
                        """,
                        (error_message, message_id, queue_name),
                    )
                    logger.info(f"Requeued message {message_id} (retry {retries + 1}/{max_retries})")
                else:
                    # Mark as permanently failed
                    cursor.execute(
                        """
                        UPDATE dramatiq_queue
                        SET status = 'failed',
                            completed_at = NOW(),
                            error_message = %s
                        WHERE message_id = %s AND queue_name = %s
                        """,
                        (error_message, message_id, queue_name),
                    )
                    logger.warning(f"Message {message_id} permanently failed: {error_message}")

                conn.commit()
                return True
        except Exception as e:
            conn.rollback()
            logger.error(f"Failed to nack message {message_id}: {e}")
            raise
        finally:
            conn.close()

    def cancel(self, queue_name: str, message_id: str) -> bool:
        """Cancel a pending message.

        Args:
            queue_name: Name of the queue
            message_id: The message ID to cancel

        Returns:
            True if cancelled, False if not found or not pending
        """
        conn = self._get_connection()
        try:
            with conn.cursor() as cursor:
                cursor.execute(
                    """
                    UPDATE dramatiq_queue
                    SET status = 'cancelled', completed_at = NOW()
                    WHERE message_id = %s AND queue_name = %s AND status IN ('pending', 'running')
                    RETURNING id
                    """,
                    (message_id, queue_name),
                )
                result = cursor.fetchone()
                conn.commit()
                return result is not None
        except Exception as e:
            conn.rollback()
            logger.error(f"Failed to cancel message {message_id}: {e}")
            raise
        finally:
            conn.close()

    def get_queue_depth(self, queue_name: str = "default") -> int:
        """Get the number of pending messages in a queue.

        Args:
            queue_name: Name of the queue (default: "default")

        Returns:
            Number of pending messages
        """
        conn = self._get_connection()
        try:
            with conn.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT COUNT(*) FROM dramatiq_queue
                    WHERE queue_name = %s AND status = 'pending'
                    """,
                    (queue_name,),
                )
                return cursor.fetchone()[0]
        finally:
            conn.close()

    def get_running_count(self, queue_name: str = "default") -> int:
        """Get the number of running messages in a queue.

        Args:
            queue_name: Name of the queue (default: "default")

        Returns:
            Number of running messages
        """
        conn = self._get_connection()
        try:
            with conn.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT COUNT(*) FROM dramatiq_queue
                    WHERE queue_name = %s AND status = 'running'
                    """,
                    (queue_name,),
                )
                return cursor.fetchone()[0]
        finally:
            conn.close()

    def get_active_workers(self) -> list[dict[str, Any]]:
        """Get list of active workers.

        Returns:
            List of worker info dicts
        """
        conn = self._get_connection()
        try:
            with conn.cursor(cursor_factory=RealDictCursor) as cursor:
                cursor.execute(
                    """
                    SELECT DISTINCT worker_id,
                           COUNT(*) as running_jobs,
                           MIN(started_at) as oldest_job_started
                    FROM dramatiq_queue
                    WHERE status = 'running' AND worker_id IS NOT NULL
                    GROUP BY worker_id
                    """
                )
                return [dict(row) for row in cursor.fetchall()]
        finally:
            conn.close()

    def get_stats(self, queue_name: str = "default") -> dict[str, Any]:
        """Get queue statistics.

        Args:
            queue_name: Name of the queue

        Returns:
            Dict with queue statistics
        """
        conn = self._get_connection()
        try:
            with conn.cursor(cursor_factory=RealDictCursor) as cursor:
                cursor.execute(
                    """
                    SELECT
                        COUNT(*) FILTER (WHERE status = 'pending') as pending,
                        COUNT(*) FILTER (WHERE status = 'running') as running,
                        COUNT(*) FILTER (WHERE status = 'completed') as completed,
                        COUNT(*) FILTER (WHERE status = 'failed') as failed,
                        COUNT(*) FILTER (WHERE status = 'cancelled') as cancelled,
                        COUNT(DISTINCT worker_id) FILTER (WHERE status = 'running') as active_workers
                    FROM dramatiq_queue
                    WHERE queue_name = %s
                    """,
                    (queue_name,),
                )
                row = cursor.fetchone()
                return dict(row) if row else {}
        finally:
            conn.close()

    def cleanup_old_messages(self, days: int = 7) -> int:
        """Remove completed/failed messages older than specified days.

        Args:
            days: Number of days to keep messages

        Returns:
            Number of messages deleted
        """
        conn = self._get_connection()
        try:
            with conn.cursor() as cursor:
                cursor.execute(
                    """
                    DELETE FROM dramatiq_queue
                    WHERE status IN ('completed', 'failed', 'cancelled')
                      AND completed_at < NOW() - INTERVAL '1 day' * %s
                    """,
                    (days,),
                )
                deleted = cursor.rowcount
                conn.commit()
                logger.info(f"Cleaned up {deleted} old messages")
                return deleted
        except Exception as e:
            conn.rollback()
            logger.error(f"Failed to cleanup messages: {e}")
            raise
        finally:
            conn.close()

    def recover_stuck_messages(self, stuck_minutes: int = 30) -> int:
        """Recover messages stuck in 'running' state.

        Messages that have been running longer than stuck_minutes are
        either requeued (if retries remain) or marked as failed.

        Args:
            stuck_minutes: Minutes after which a running message is stuck

        Returns:
            Number of messages recovered
        """
        conn = self._get_connection()
        try:
            with conn.cursor() as cursor:
                # Requeue messages that have retries remaining
                cursor.execute(
                    """
                    UPDATE dramatiq_queue
                    SET status = 'pending',
                        retries = retries + 1,
                        error_message = 'Recovered: message stuck for over '
                                        || %s || ' minutes',
                        started_at = NULL,
                        worker_id = NULL,
                        scheduled_at = NOW()
                    WHERE status = 'running'
                      AND started_at < NOW() - INTERVAL '1 minute' * %s
                      AND retries < max_retries
                    """,
                    (stuck_minutes, stuck_minutes),
                )
                requeued = cursor.rowcount

                # Fail messages that have exhausted retries
                cursor.execute(
                    """
                    UPDATE dramatiq_queue
                    SET status = 'failed',
                        completed_at = NOW(),
                        error_message = 'Recovered: message stuck for over '
                                        || %s || ' minutes (max retries reached)'
                    WHERE status = 'running'
                      AND started_at < NOW() - INTERVAL '1 minute' * %s
                      AND retries >= max_retries
                    """,
                    (stuck_minutes, stuck_minutes),
                )
                failed = cursor.rowcount

                conn.commit()
                total = requeued + failed
                if total > 0:
                    logger.info(
                        f"Recovered {total} stuck messages "
                        f"(requeued={requeued}, failed={failed})"
                    )
                return total
        except Exception as e:
            conn.rollback()
            logger.error(f"Failed to recover stuck messages: {e}")
            raise
        finally:
            conn.close()

    @property
    def worker_id(self) -> str:
        """Get the worker ID for this broker instance."""
        return self._worker_id


def init_broker(connection_string: Optional[str] = None) -> PostgreSQLBroker:
    """Initialize the global broker instance.

    Args:
        connection_string: Optional connection string (uses default if not provided)

    Returns:
        The broker instance
    """
    global _broker

    if connection_string is None:
        connection_string = get_app_db_uri()

    if connection_string is None:
        raise ValueError("Database connection string not configured")

    _broker = PostgreSQLBroker(connection_string)
    logger.info(f"Initialized PostgreSQL broker (worker: {_broker.worker_id})")
    return _broker


def get_broker() -> PostgreSQLBroker:
    """Get the global broker instance, auto-initializing if needed.

    Returns:
        The broker instance

    Raises:
        RuntimeError: If broker cannot be initialized
    """
    global _broker

    if _broker is None:
        # Auto-initialize with default connection
        connection_string = get_app_db_uri()
        if not connection_string:
            raise RuntimeError(
                "Cannot initialize broker: database connection string not configured. "
                "Ensure APP_DB_* or SUPABASE_DB_* environment variables are set."
            )
        _broker = init_broker(connection_string)

    return _broker

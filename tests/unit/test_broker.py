"""Unit tests for the PostgreSQL broker."""

import json
from unittest.mock import MagicMock, patch, call
from uuid import uuid4

import pytest

from core.scheduler.broker import PostgreSQLBroker, get_broker, init_broker


class TestPostgreSQLBrokerEnqueue:
    """Tests for message enqueue."""

    @pytest.fixture
    def broker(self):
        return PostgreSQLBroker("postgresql://test:test@localhost/test")

    @patch("core.scheduler.broker.psycopg2.connect")
    def test_enqueue_returns_message_id(self, mock_connect, broker):
        """Enqueue returns a UUID message ID."""
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_conn.cursor.return_value.__enter__ = MagicMock(return_value=mock_cursor)
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        mock_connect.return_value = mock_conn

        msg_id = broker.enqueue("scheduler", {"job_id": "123"})

        assert msg_id is not None
        assert len(msg_id) == 36  # UUID format
        mock_conn.commit.assert_called_once()
        mock_conn.close.assert_called_once()

    @patch("core.scheduler.broker.psycopg2.connect")
    def test_enqueue_with_priority(self, mock_connect, broker):
        """Enqueue passes priority to SQL."""
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_conn.cursor.return_value.__enter__ = MagicMock(return_value=mock_cursor)
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        mock_connect.return_value = mock_conn

        broker.enqueue("scheduler", {"job_id": "123"}, priority=5)

        # Verify the priority was passed
        insert_call = mock_cursor.execute.call_args
        params = insert_call[0][1]
        assert params[3] == 5  # priority is the 4th param

    @patch("core.scheduler.broker.psycopg2.connect")
    def test_enqueue_rollback_on_error(self, mock_connect, broker):
        """Enqueue rolls back on database error."""
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_cursor.execute.side_effect = Exception("DB error")
        mock_conn.cursor.return_value.__enter__ = MagicMock(return_value=mock_cursor)
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        mock_connect.return_value = mock_conn

        with pytest.raises(Exception, match="DB error"):
            broker.enqueue("scheduler", {"job_id": "123"})

        mock_conn.rollback.assert_called_once()


class TestPostgreSQLBrokerDequeue:
    """Tests for message dequeue."""

    @pytest.fixture
    def broker(self):
        return PostgreSQLBroker("postgresql://test:test@localhost/test")

    @patch("core.scheduler.broker.psycopg2.connect")
    def test_dequeue_returns_message(self, mock_connect, broker):
        """Dequeue returns a message dict when available."""
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_cursor.fetchone.return_value = {
            "id": 1,
            "message_id": uuid4(),
            "message_data": {"job_id": "123"},
            "retries": 0,
            "max_retries": 3,
        }
        mock_conn.cursor.return_value.__enter__ = MagicMock(return_value=mock_cursor)
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        mock_connect.return_value = mock_conn

        msg = broker.dequeue("scheduler")

        assert msg is not None
        assert msg["data"] == {"job_id": "123"}

    @patch("core.scheduler.broker.psycopg2.connect")
    def test_dequeue_returns_none_when_empty(self, mock_connect, broker):
        """Dequeue returns None when no messages available."""
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_cursor.fetchone.return_value = None
        mock_conn.cursor.return_value.__enter__ = MagicMock(return_value=mock_cursor)
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        mock_connect.return_value = mock_conn

        msg = broker.dequeue("scheduler")

        assert msg is None


class TestPostgreSQLBrokerAckNack:
    """Tests for ack/nack."""

    @pytest.fixture
    def broker(self):
        return PostgreSQLBroker("postgresql://test:test@localhost/test")

    @patch("core.scheduler.broker.psycopg2.connect")
    def test_ack_returns_true(self, mock_connect, broker):
        """Ack returns True when message found."""
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_cursor.fetchone.return_value = (1,)
        mock_conn.cursor.return_value.__enter__ = MagicMock(return_value=mock_cursor)
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        mock_connect.return_value = mock_conn

        result = broker.ack("scheduler", "msg-123")

        assert result is True
        mock_conn.commit.assert_called_once()

    @patch("core.scheduler.broker.psycopg2.connect")
    def test_nack_requeues_with_retries(self, mock_connect, broker):
        """Nack requeues a message when retries remain."""
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        # First fetchone: get retry info
        mock_cursor.fetchone.return_value = {"retries": 0, "max_retries": 3}
        mock_conn.cursor.return_value.__enter__ = MagicMock(return_value=mock_cursor)
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        mock_connect.return_value = mock_conn

        result = broker.nack("scheduler", "msg-123", error_message="test error")

        assert result is True
        # Should call execute twice: first to get retries, then to update
        assert mock_cursor.execute.call_count == 2

    @patch("core.scheduler.broker.psycopg2.connect")
    def test_nack_fails_when_max_retries(self, mock_connect, broker):
        """Nack marks as failed when retries exhausted."""
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_cursor.fetchone.return_value = {"retries": 3, "max_retries": 3}
        mock_conn.cursor.return_value.__enter__ = MagicMock(return_value=mock_cursor)
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        mock_connect.return_value = mock_conn

        result = broker.nack("scheduler", "msg-123", error_message="final error")

        assert result is True
        # Verify the failed status update SQL contains 'failed'
        last_execute = mock_cursor.execute.call_args_list[-1]
        sql = last_execute[0][0]
        assert "failed" in sql.lower()

    @patch("core.scheduler.broker.psycopg2.connect")
    def test_nack_not_found(self, mock_connect, broker):
        """Nack returns False when message not found."""
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_cursor.fetchone.return_value = None
        mock_conn.cursor.return_value.__enter__ = MagicMock(return_value=mock_cursor)
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        mock_connect.return_value = mock_conn

        result = broker.nack("scheduler", "msg-not-found")

        assert result is False


class TestPostgreSQLBrokerCancel:
    """Tests for cancel."""

    @pytest.fixture
    def broker(self):
        return PostgreSQLBroker("postgresql://test:test@localhost/test")

    @patch("core.scheduler.broker.psycopg2.connect")
    def test_cancel_returns_true(self, mock_connect, broker):
        """Cancel returns True when pending message found."""
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_cursor.fetchone.return_value = (1,)
        mock_conn.cursor.return_value.__enter__ = MagicMock(return_value=mock_cursor)
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        mock_connect.return_value = mock_conn

        result = broker.cancel("scheduler", "msg-123")

        assert result is True


class TestPostgreSQLBrokerStats:
    """Tests for stats and cleanup."""

    @pytest.fixture
    def broker(self):
        return PostgreSQLBroker("postgresql://test:test@localhost/test")

    @patch("core.scheduler.broker.psycopg2.connect")
    def test_get_stats(self, mock_connect, broker):
        """Get stats returns queue statistics."""
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_cursor.fetchone.return_value = {
            "pending": 5,
            "running": 2,
            "completed": 100,
            "failed": 3,
            "cancelled": 1,
            "active_workers": 2,
        }
        mock_conn.cursor.return_value.__enter__ = MagicMock(return_value=mock_cursor)
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        mock_connect.return_value = mock_conn

        stats = broker.get_stats("scheduler")

        assert stats["pending"] == 5
        assert stats["running"] == 2

    @patch("core.scheduler.broker.psycopg2.connect")
    def test_cleanup_old_messages(self, mock_connect, broker):
        """Cleanup returns count of deleted messages."""
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_cursor.rowcount = 10
        mock_conn.cursor.return_value.__enter__ = MagicMock(return_value=mock_cursor)
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        mock_connect.return_value = mock_conn

        deleted = broker.cleanup_old_messages(days=7)

        assert deleted == 10
        mock_conn.commit.assert_called_once()

    @patch("core.scheduler.broker.psycopg2.connect")
    def test_recover_stuck_messages(self, mock_connect, broker):
        """Recover stuck messages returns total recovered."""
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        # First call: requeued = 2, second call: failed = 1
        mock_cursor.rowcount = 2  # Will be used for both calls
        mock_conn.cursor.return_value.__enter__ = MagicMock(return_value=mock_cursor)
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        mock_connect.return_value = mock_conn

        total = broker.recover_stuck_messages(stuck_minutes=30)

        # 2 requeued + 2 failed (rowcount returns 2 for both)
        assert total == 4
        mock_conn.commit.assert_called_once()


class TestBrokerGlobalHelpers:
    """Tests for init_broker and get_broker."""

    @patch("core.scheduler.broker.get_app_db_uri")
    def test_init_broker(self, mock_uri):
        """init_broker creates a broker instance."""
        mock_uri.return_value = "postgresql://test"
        broker = init_broker("postgresql://test")
        assert isinstance(broker, PostgreSQLBroker)

    @patch("core.scheduler.broker.get_app_db_uri")
    def test_get_broker_auto_initializes(self, mock_uri):
        """get_broker auto-initializes if needed."""
        mock_uri.return_value = "postgresql://test"

        import core.scheduler.broker as mod
        original = mod._broker
        mod._broker = None
        try:
            broker = get_broker()
            assert isinstance(broker, PostgreSQLBroker)
        finally:
            mod._broker = original

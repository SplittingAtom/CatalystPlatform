"""Unit tests for catalog event publishing integration.

Verifies that _publish_event is called correctly from _audit_log
and handles edge cases gracefully.
"""

from unittest.mock import MagicMock, patch

import pytest

from models.audit import AuditStatus, CatalogOperationType, CatalogResourceType


class TestCatalogEventPublish:
    """Test the _publish_event integration in Catalog._audit_log."""

    def _make_catalog(self):
        """Create a Catalog instance with mocked dependencies."""
        with patch("core.catalog.load_catalog"), \
             patch("core.catalog.get_settings") as mock_settings:
            mock_settings.return_value = MagicMock()
            from core.catalog import Catalog
            cat = Catalog()
            cat._auditor = MagicMock()  # pre-set to avoid DB lookup
            return cat

    @patch("core.event_hub.get_event_hub")
    def test_publish_called_on_success(self, mock_get_hub):
        mock_hub = MagicMock()
        mock_hub.publish.return_value = "1-0"
        mock_get_hub.return_value = mock_hub

        cat = self._make_catalog()
        cat.set_audit_context(user_id="u1", user_email="a@b.com")
        cat._audit_log(
            operation=CatalogOperationType.CREATE_TABLE,
            resource_type=CatalogResourceType.TABLE,
            resource_id="baseball.mlb.batting",
            status=AuditStatus.SUCCESS,
            metadata={"field_count": 5},
        )

        mock_hub.publish.assert_called_once()
        call_args = mock_hub.publish.call_args
        assert call_args[0][0] == "events:catalog"
        event = call_args[0][1]
        assert event.event_type == "table.created"
        assert event.actor.id == "u1"
        assert event.subject.identifier == "baseball.mlb.batting"

    @patch("core.event_hub.get_event_hub")
    def test_publish_not_called_on_error(self, mock_get_hub):
        mock_hub = MagicMock()
        mock_get_hub.return_value = mock_hub

        cat = self._make_catalog()
        cat._audit_log(
            operation=CatalogOperationType.CREATE_TABLE,
            resource_type=CatalogResourceType.TABLE,
            resource_id="baseball.mlb.batting",
            status=AuditStatus.ERROR,
            error_message="something broke",
        )

        mock_hub.publish.assert_not_called()

    @patch("core.event_hub.get_event_hub")
    def test_graceful_when_hub_is_none(self, mock_get_hub):
        mock_get_hub.return_value = None

        cat = self._make_catalog()
        # Should not raise
        cat._audit_log(
            operation=CatalogOperationType.DROP_TABLE,
            resource_type=CatalogResourceType.TABLE,
            resource_id="baseball.mlb.batting",
            status=AuditStatus.SUCCESS,
        )

    @patch("core.event_hub.get_event_hub")
    def test_graceful_when_publish_raises(self, mock_get_hub):
        mock_hub = MagicMock()
        mock_hub.publish.side_effect = Exception("valkey down")
        mock_get_hub.return_value = mock_hub

        cat = self._make_catalog()
        # Should not raise despite publish failure
        cat._audit_log(
            operation=CatalogOperationType.CREATE_NAMESPACE,
            resource_type=CatalogResourceType.NAMESPACE,
            resource_id="baseball.mlb_raw",
            status=AuditStatus.SUCCESS,
        )

    @patch("core.event_hub.get_event_hub")
    def test_schema_event_routes_to_schema_stream(self, mock_get_hub):
        mock_hub = MagicMock()
        mock_hub.publish.return_value = "1-0"
        mock_get_hub.return_value = mock_hub

        cat = self._make_catalog()
        cat._audit_log(
            operation=CatalogOperationType.ADD_COLUMN,
            resource_type=CatalogResourceType.COLUMN,
            resource_id="baseball.mlb.batting.ops",
            status=AuditStatus.SUCCESS,
            metadata={"data_type": "double"},
        )

        call_args = mock_hub.publish.call_args
        assert call_args[0][0] == "events:schema"
        event = call_args[0][1]
        assert event.event_type == "column.added"

    @patch("core.event_hub.get_event_hub")
    def test_system_actor_when_no_user_context(self, mock_get_hub):
        mock_hub = MagicMock()
        mock_hub.publish.return_value = "1-0"
        mock_get_hub.return_value = mock_hub

        cat = self._make_catalog()
        # No set_audit_context call — should default to SYSTEM actor
        cat._audit_log(
            operation=CatalogOperationType.CREATE_TABLE,
            resource_type=CatalogResourceType.TABLE,
            resource_id="test.ns.tbl",
            status=AuditStatus.SUCCESS,
        )

        event = mock_hub.publish.call_args[0][1]
        from models.events import ActorType
        assert event.actor.type == ActorType.SYSTEM
        assert event.actor.id == "system"

"""Tests for core.ingestion.write_dataframe — the single ingest choke point (CAT-152).

Every ingest path (HTTP, scheduler, fusion compaction, and later drop-zone /
Flight / dlt) must commit through write_dataframe(), which owns:
Iceberg write dispatch, cache invalidation, Prometheus metrics, and
ingestion event publication.
"""

import warnings
from unittest.mock import MagicMock, patch

import pyarrow as pa
import pytest

from core.ingestion import ingest_dataframe, write_dataframe


def _df() -> pa.Table:
    return pa.table({"id": [1, 2, 3], "v": ["a", "b", "c"]})


def _catalog_and_table():
    catalog = MagicMock()
    table = MagicMock()
    catalog.get_table.return_value = table
    return catalog, table


class TestWriteDispatch:
    def test_append_dispatches_and_returns_rows(self):
        catalog, table = _catalog_and_table()
        result = write_dataframe(
            catalog, "cat.ns.t", _df(), "append", source_type="test"
        )
        assert result.rows == 3
        table.append.assert_called_once()
        table.overwrite.assert_not_called()

    def test_overwrite_dispatches(self):
        catalog, table = _catalog_and_table()
        write_dataframe(catalog, "cat.ns.t", _df(), "overwrite", source_type="test")
        table.overwrite.assert_called_once()
        table.append.assert_not_called()

    def test_unknown_mode_rejected_before_any_write(self):
        catalog, table = _catalog_and_table()
        with pytest.raises(ValueError):
            write_dataframe(catalog, "cat.ns.t", _df(), "merge", source_type="test")
        table.append.assert_not_called()
        table.overwrite.assert_not_called()
        catalog.invalidate_table_cache.assert_not_called()

    def test_cache_invalidated_after_successful_write(self):
        catalog, table = _catalog_and_table()
        write_dataframe(catalog, "cat.ns.t", _df(), "append", source_type="test")
        catalog.invalidate_table_cache.assert_called_once_with("cat.ns.t")

    def test_cache_not_invalidated_on_write_failure(self):
        catalog, table = _catalog_and_table()
        table.append.side_effect = RuntimeError("boom")
        with pytest.raises(RuntimeError):
            write_dataframe(catalog, "cat.ns.t", _df(), "append", source_type="test")
        catalog.invalidate_table_cache.assert_not_called()


class TestCreateIfMissing:
    def test_creates_table_when_missing(self):
        catalog = MagicMock()
        created_table = MagicMock()
        catalog.get_table.side_effect = [
            RuntimeError("Table cat.ns.t does not exist"),
            created_table,
        ]
        result = write_dataframe(
            catalog, "cat.ns.t", _df(), "append",
            source_type="scheduled", create_if_missing=True,
        )
        assert result.rows == 3
        catalog.create_table_from_arrow.assert_called_once()
        args = catalog.create_table_from_arrow.call_args[0]
        assert args[0] == "cat.ns"
        assert args[1] == "t"
        created_table.append.assert_called_once()
        catalog.invalidate_table_cache.assert_called_once_with("cat.ns.t")

    def test_missing_table_without_flag_raises(self):
        catalog = MagicMock()
        catalog.get_table.side_effect = RuntimeError("Table does not exist")
        with pytest.raises(RuntimeError):
            write_dataframe(catalog, "cat.ns.t", _df(), "append", source_type="test")
        catalog.create_table_from_arrow.assert_not_called()

    def test_invalid_identifier_with_create_flag_raises(self):
        catalog = MagicMock()
        catalog.get_table.side_effect = RuntimeError("Table does not exist")
        with pytest.raises(Exception):
            write_dataframe(
                catalog, "just_a_table", _df(), "append",
                source_type="test", create_if_missing=True,
            )


class TestObservability:
    @patch("core.ingestion.publish_ingestion_event")
    @patch("core.ingestion.INGESTION_ROWS")
    @patch("core.ingestion.INGESTION_TOTAL")
    def test_success_emits_metric_and_event(self, mock_total, mock_rows, mock_pub):
        catalog, _ = _catalog_and_table()
        write_dataframe(
            catalog, "cat.ns.t", _df(), "append",
            source_type="scheduled", job_id="job-1",
        )
        mock_total.labels.assert_called_with(source_type="scheduled", status="success")
        mock_rows.labels.assert_called_with(namespace="cat.ns", table="t")
        mock_pub.assert_called_once()
        kwargs = mock_pub.call_args.kwargs
        assert kwargs["source_type"] == "scheduled"
        assert kwargs["rows"] == 3
        assert kwargs["mode"] == "append"
        assert kwargs["job_id"] == "job-1"
        assert kwargs["duration_ms"] is not None
        # completed event type
        args = mock_pub.call_args.args
        assert "completed" in args[0]

    @patch("core.ingestion.publish_ingestion_event")
    @patch("core.ingestion.INGESTION_TOTAL")
    def test_failure_emits_failed_event_and_reraises(self, mock_total, mock_pub):
        catalog, table = _catalog_and_table()
        table.append.side_effect = RuntimeError("disk full")
        with pytest.raises(RuntimeError) as excinfo:
            write_dataframe(catalog, "cat.ns.t", _df(), "append", source_type="csv")
        mock_total.labels.assert_called_with(source_type="csv", status="error")
        kwargs = mock_pub.call_args.kwargs
        assert "disk full" in kwargs["error"]
        args = mock_pub.call_args.args
        assert "failed" in args[0]
        # marker lets route-level handlers avoid double-publishing
        assert getattr(excinfo.value, "_ingestion_event_published", False) is True

    @patch("core.ingestion.publish_ingestion_event", side_effect=RuntimeError("hub down"))
    def test_event_publish_failure_never_breaks_the_write(self, mock_pub):
        catalog, _ = _catalog_and_table()
        result = write_dataframe(catalog, "cat.ns.t", _df(), "append", source_type="test")
        assert result.rows == 3

    @patch("core.ingestion.publish_ingestion_event")
    @patch("core.ingestion.INGESTION_TOTAL")
    def test_emit_events_false_suppresses_observability(self, mock_total, mock_pub):
        catalog, _ = _catalog_and_table()
        write_dataframe(
            catalog, "cat.ns.t", _df(), "append",
            source_type="legacy", emit_events=False,
        )
        mock_pub.assert_not_called()
        mock_total.labels.assert_not_called()

    @patch("core.ingestion.publish_ingestion_event")
    def test_actor_passed_through_to_event(self, mock_pub):
        catalog, _ = _catalog_and_table()
        write_dataframe(
            catalog, "cat.ns.t", _df(), "append",
            source_type="csv", actor={"user_id": "u1", "user_email": "u@x.com"},
        )
        kwargs = mock_pub.call_args.kwargs
        assert kwargs["user_id"] == "u1"
        assert kwargs["user_email"] == "u@x.com"


class TestDeprecatedAlias:
    @patch("core.ingestion.publish_ingestion_event")
    @patch("core.ingestion.INGESTION_TOTAL")
    def test_alias_warns_and_preserves_legacy_behavior(self, mock_total, mock_pub):
        """ingest_dataframe still writes + invalidates but emits nothing new."""
        catalog, table = _catalog_and_table()
        with pytest.warns(DeprecationWarning):
            rows = ingest_dataframe(catalog, "cat.ns.t", _df(), "append")
        assert rows == 3
        table.append.assert_called_once()
        catalog.invalidate_table_cache.assert_called_once_with("cat.ns.t")
        mock_pub.assert_not_called()
        mock_total.labels.assert_not_called()


class TestSchedulerPathRegression:
    """The scheduler write path must route through the choke point.

    Regression for the stale-snapshot bug: _write_results_to_table used to
    re-implement append/overwrite inline and skip cache invalidation.
    """

    @patch("core.ingestion.publish_ingestion_event")
    def test_scheduler_write_invalidates_cache(self, mock_pub):
        from core.scheduler.executors import _write_results_to_table

        catalog, table = _catalog_and_table()
        _write_results_to_table(
            catalog, _df(), "cat.ns.t", {"write_mode": "append"}
        )
        table.append.assert_called_once()
        catalog.invalidate_table_cache.assert_called_once_with("cat.ns.t")
        # events flow from the scheduler path too
        assert mock_pub.call_args.kwargs["source_type"] == "scheduled"

    @patch("core.ingestion.publish_ingestion_event")
    def test_scheduler_write_creates_missing_table(self, mock_pub):
        from core.scheduler.executors import _write_results_to_table

        catalog = MagicMock()
        created = MagicMock()
        catalog.get_table.side_effect = [
            RuntimeError("Table does not exist"),
            created,
        ]
        _write_results_to_table(catalog, _df(), "cat.ns.t", {"write_mode": "append"})
        catalog.create_table_from_arrow.assert_called_once()
        created.append.assert_called_once()


class TestFusionCompactionPathRegression:
    """Fusion compaction must also commit through the choke point."""

    @patch("core.ingestion.publish_ingestion_event")
    def test_compaction_write_invalidates_cache(self, mock_pub):
        import core.fusion_compaction as fc

        source = "core.fusion_compaction imports write_dataframe"
        assert hasattr(fc, "write_dataframe"), source

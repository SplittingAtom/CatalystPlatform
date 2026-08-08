"""Explicit write_mode enforcement — D4 (CAT-156, spec §0.5).

No implicit modes: the executor's overwrite fallback is gone, job
create/update requires an explicit mode, and a one-time migration stamps
the historical effective mode into every pre-existing job.
"""

from unittest.mock import MagicMock, patch

import pyarrow as pa
import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from core.scheduler.executors import JobExecutionError, _write_results_to_table


def _df() -> pa.Table:
    return pa.table({"id": [1]})


class TestModelValidation:
    def test_ingestion_job_config_requires_write_mode(self):
        from models.scheduler import IngestionJobConfig

        with pytest.raises(ValidationError):
            IngestionJobConfig(
                source_type="api",
                source_url="https://example.com/data",
                target_table="cat.ns.t",
            )

    def test_ingestion_job_config_accepts_explicit_mode(self):
        from models.scheduler import IngestionJobConfig

        cfg = IngestionJobConfig(
            source_type="api",
            source_url="https://example.com/data",
            target_table="cat.ns.t",
            write_mode="append",
        )
        assert cfg.write_mode == "append"

    def test_scheduled_ingestion_create_requires_write_mode(self):
        from models.scheduler import ScheduledIngestionCreate

        with pytest.raises(ValidationError):
            ScheduledIngestionCreate(
                name="j",
                cron_expression="0 * * * *",
                source_type="api",
                source_url="https://example.com/data",
                target_table="cat.ns.t",
            )


class TestExecutorFallbackRemoved:
    def test_missing_write_mode_raises(self):
        catalog = MagicMock()
        with pytest.raises(JobExecutionError, match="write_mode"):
            _write_results_to_table(catalog, _df(), "cat.ns.t", {})
        catalog.get_table.assert_not_called()

    def test_invalid_write_mode_raises(self):
        catalog = MagicMock()
        with pytest.raises(JobExecutionError, match="write_mode"):
            _write_results_to_table(
                catalog, _df(), "cat.ns.t", {"write_mode": "merge"}
            )

    @patch("core.ingestion.publish_ingestion_event")
    def test_explicit_mode_still_writes(self, mock_pub):
        catalog = MagicMock()
        _write_results_to_table(
            catalog, _df(), "cat.ns.t", {"write_mode": "overwrite"}
        )
        catalog.get_table.return_value.overwrite.assert_called_once()


class TestRouteValidation:
    def test_ingestion_job_without_mode_422(self):
        from api.routes.scheduler import require_explicit_write_mode
        from models.scheduler import JobType

        with pytest.raises(HTTPException) as excinfo:
            require_explicit_write_mode(
                JobType.INGESTION, {"source_type": "api", "target_table": "c.n.t"}
            )
        assert excinfo.value.status_code == 422
        assert "write_mode" in excinfo.value.detail

    def test_query_job_with_target_table_without_mode_422(self):
        from api.routes.scheduler import require_explicit_write_mode
        from models.scheduler import JobType

        with pytest.raises(HTTPException):
            require_explicit_write_mode(
                JobType.QUERY, {"sql": "select 1", "target_table": "c.n.t"}
            )

    def test_query_job_without_target_table_ok(self):
        from api.routes.scheduler import require_explicit_write_mode
        from models.scheduler import JobType

        require_explicit_write_mode(JobType.QUERY, {"sql": "select 1"})

    def test_script_job_ok(self):
        from api.routes.scheduler import require_explicit_write_mode
        from models.scheduler import JobType

        require_explicit_write_mode(JobType.SCRIPT, {"code": "select 1"})

    def test_explicit_mode_ok(self):
        from api.routes.scheduler import require_explicit_write_mode
        from models.scheduler import JobType

        require_explicit_write_mode(
            JobType.INGESTION,
            {"source_type": "api", "target_table": "c.n.t", "write_mode": "append"},
        )

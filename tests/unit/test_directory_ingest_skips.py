"""Directory-ingest skip reporting + strict concat (CAT-154, spec §0.3).

Unreadable files must be logged and reported in skipped_files — never
silently dropped. Schema-mismatched files are skipped-and-reported by
default; diagonal (null-filling) concat requires evolve_schema=true.
"""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from core.scheduler.executors import JobExecutionError, read_files_to_polars


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    (tmp_path / "a.csv").write_text("id,v\n1,x\n2,y\n")
    (tmp_path / "b.csv").write_text("id,v\n3,z\n")
    return tmp_path


class TestUnreadableFiles:
    def test_unreadable_file_reported_not_silent(self, data_dir):
        bad = data_dir / "bad.parquet"
        bad.write_bytes(b"\x00\x01 not a parquet file")
        files = sorted(data_dir.iterdir())

        df, skipped = read_files_to_polars(files)

        assert df.height == 3  # both good csvs
        assert len(skipped) == 1
        assert skipped[0]["path"] == str(bad)
        assert skipped[0]["reason"]  # non-empty reason

    def test_all_unreadable_raises_with_reasons(self, tmp_path):
        bad = tmp_path / "bad.parquet"
        bad.write_bytes(b"junk")
        with pytest.raises(JobExecutionError) as excinfo:
            read_files_to_polars([bad])
        assert "bad.parquet" in str(excinfo.value)


class TestStrictSchema:
    def test_mismatched_file_skipped_and_reported(self, data_dir):
        (data_dir / "c.csv").write_text("id,other_col\n9,q\n")
        files = sorted(data_dir.iterdir())

        df, skipped = read_files_to_polars(files)

        assert df.height == 3  # a.csv + b.csv only
        assert "other_col" not in df.columns
        assert len(skipped) == 1
        assert skipped[0]["path"].endswith("c.csv")
        assert "schema" in skipped[0]["reason"].lower()

    def test_evolve_schema_uses_diagonal_concat(self, data_dir):
        (data_dir / "c.csv").write_text("id,other_col\n9,q\n")
        files = sorted(data_dir.iterdir())

        df, skipped = read_files_to_polars(files, evolve_schema=True)

        assert df.height == 4
        assert "other_col" in df.columns
        assert skipped == []


class TestSchedulerDirectoryOutput:
    def test_job_output_includes_skipped_files(self, data_dir, monkeypatch):
        from core.scheduler.executors import execute_ingestion_job
        from tests.unit.test_ingestion_events import _make_job

        monkeypatch.setenv("INGESTION_ALLOWED_PATHS", str(data_dir))
        # module-level cache of allowed paths predates the monkeypatch
        import core.scheduler.executors as ex
        monkeypatch.setattr(ex, "ALLOWED_INGESTION_PATHS", [str(data_dir)])

        bad = data_dir / "bad.parquet"
        bad.write_bytes(b"junk")

        job = _make_job({
            "source_type": "directory",
            "source_path": str(data_dir),
            "file_pattern": "*",
            "target_table": "cat.ns.t",
            "write_mode": "append",
        })
        with patch("core.catalog.Catalog") as mock_catalog_cls, \
             patch("core.ingestion.publish_ingestion_event"):
            mock_catalog_cls.return_value = MagicMock()
            result = execute_ingestion_job(job)

        assert result.success is True
        assert result.output["rows_ingested"] == 3
        skipped = result.output["skipped_files"]
        assert len(skipped) == 1
        assert skipped[0]["path"] == str(bad)

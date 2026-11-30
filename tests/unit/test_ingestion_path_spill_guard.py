"""CAT-282: ingestion must not read the DuckDB spill root; /tmp is not allowed by default."""

import pytest

from core.scheduler.executors import JobExecutionError, validate_source_path


def test_default_allowed_paths_exclude_tmp(monkeypatch):
    monkeypatch.delenv("INGESTION_ALLOWED_PATHS", raising=False)
    monkeypatch.delenv("CATALYST_ALLOWED_INGESTION_PATHS", raising=False)
    from config.settings import _ingestion_allowed_paths

    assert "/tmp" not in _ingestion_allowed_paths()


def test_spill_root_rejected_even_when_allowed(tmp_path, monkeypatch):
    spill = tmp_path / "spill"
    (spill / "q-abc").mkdir(parents=True)
    f = spill / "q-abc" / "block.tmp"
    f.write_text("x")
    monkeypatch.setattr("core.scheduler.executors.ALLOWED_INGESTION_PATHS", [str(tmp_path)])
    monkeypatch.setenv("DUCKDB_TEMP_DIR", str(spill))
    for p in (spill, spill / "q-abc", f):
        with pytest.raises(JobExecutionError, match="spill"):
            validate_source_path(str(p))


def test_spill_root_rejected_through_symlink(tmp_path, monkeypatch):
    spill = tmp_path / "spill"
    spill.mkdir()
    link = tmp_path / "link"
    link.symlink_to(spill)
    monkeypatch.setattr("core.scheduler.executors.ALLOWED_INGESTION_PATHS", [str(tmp_path)])
    monkeypatch.setenv("DUCKDB_TEMP_DIR", str(spill))
    with pytest.raises(JobExecutionError, match="spill"):
        validate_source_path(str(link))


def test_other_paths_still_allowed(tmp_path, monkeypatch):
    ok = tmp_path / "data.csv"
    ok.write_text("a")
    monkeypatch.setattr("core.scheduler.executors.ALLOWED_INGESTION_PATHS", [str(tmp_path)])
    monkeypatch.setenv("DUCKDB_TEMP_DIR", str(tmp_path / "spill"))
    assert validate_source_path(str(ok)) == str(ok.resolve())

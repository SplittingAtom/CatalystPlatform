"""DuckDB per-pod memory ceiling check (CAT-84)."""

import logging

import pytest

from core.duckdb_budget import check_budget, container_memory_limit, parse_size

GIB = 1024**3


@pytest.mark.parametrize(
    "raw,expected",
    [("768MB", 768 * 1000**2), ("4GB", 4 * 1000**3), ("1.5GiB", int(1.5 * GIB)), ("512", 512), (" 2 gb ", 2 * 1000**3)],
)
def test_parse_size(raw, expected):
    assert parse_size(raw) == expected


@pytest.mark.parametrize("raw", ["", "lots", "4XB", "-1GB"])
def test_parse_size_rejects_junk(raw):
    assert parse_size(raw) is None


def test_old_config_did_not_fit_6gi_pod():
    # 2 uvicorn workers x pool 4 x 4GB = 32 GB in a 6Gi pod.
    result = check_budget(2, 4, "4GB", 6 * GIB)
    assert result.ceiling_bytes == 32 * 1000**3
    assert not result.fits


def test_cat84_config_fits_6gi_pod():
    # 2 workers x pool 2 x 768MB ~= 3.07 GB, under 75% of 6 GiB (4.5 GiB).
    result = check_budget(2, 2, "768MB", 6 * GIB)
    assert result.fits
    assert result.ceiling_bytes < result.usable_bytes


def test_unknown_container_limit_is_treated_as_fitting():
    assert check_budget(2, 4, "4GB", None).fits


def test_unparseable_limit_returns_none(caplog):
    with caplog.at_level(logging.ERROR):
        assert check_budget(2, 2, "huge", 6 * GIB) is None
    assert "Cannot parse" in caplog.text


def test_container_memory_limit_reads_cgroup(tmp_path):
    f = tmp_path / "memory.max"
    f.write_text("6442450944\n")
    assert container_memory_limit(f) == 6 * GIB
    f.write_text("max\n")
    assert container_memory_limit(f) is None
    assert container_memory_limit(tmp_path / "missing") is None


def test_policy_staging_database_counts_toward_the_ceiling():
    # M4: a streamed policy-bound query holds the query database and the
    # policy staging database (same memory_limit) at the same time.
    result = check_budget(2, 4, "1GB", 6 * GIB, databases_per_query=2)
    assert result.ceiling_bytes == 2 * 4 * 2 * 1000**3
    assert result.databases_per_query == 2


def test_startup_check_counts_the_staging_database(monkeypatch):
    from core import duckdb_budget

    monkeypatch.setenv("API_WORKER_PROCESSES", "1")
    monkeypatch.setenv("QUERY_THREAD_POOL_SIZE", "1")
    monkeypatch.setattr(duckdb_budget, "container_memory_limit", lambda: None)
    from types import SimpleNamespace
    from unittest.mock import patch

    with patch("config.settings.get_duckdb_config", return_value=SimpleNamespace(memory_limit="1GB")):
        result = duckdb_budget.log_budget_at_startup()
    assert result.ceiling_bytes == duckdb_budget.DUCKDB_DATABASES_PER_QUERY * 1000**3
    assert duckdb_budget.DUCKDB_DATABASES_PER_QUERY == 2

"""Tests for the IngestionConfig settings block (CAT-155, spec §0.4)."""

import pytest

from config.settings import IngestionConfig


class TestDefaults:
    def test_defaults(self):
        cfg = IngestionConfig()
        assert cfg.max_upload_mb == 512
        assert cfg.max_request_mb == 2048
        assert cfg.batch_rows == 100_000
        assert cfg.allowed_paths == ["/data", "/var/catalyst/data", "/tmp"]
        assert cfg.rejects_enabled is True
        assert cfg.rejects_max_rows == 10_000
        assert cfg.dropzone_bucket == "catalyst-landing"
        assert cfg.dropzone_secret == ""


class TestEnvOverrides:
    def test_numeric_overrides(self, monkeypatch):
        monkeypatch.setenv("INGESTION_MAX_UPLOAD_MB", "64")
        monkeypatch.setenv("INGESTION_MAX_REQUEST_MB", "128")
        monkeypatch.setenv("INGESTION_BATCH_ROWS", "5000")
        monkeypatch.setenv("INGESTION_REJECTS_MAX_ROWS", "42")
        cfg = IngestionConfig()
        assert cfg.max_upload_mb == 64
        assert cfg.max_request_mb == 128
        assert cfg.batch_rows == 5000
        assert cfg.rejects_max_rows == 42

    def test_rejects_disabled(self, monkeypatch):
        monkeypatch.setenv("INGESTION_REJECTS_ENABLED", "false")
        assert IngestionConfig().rejects_enabled is False

    def test_dropzone_overrides(self, monkeypatch):
        monkeypatch.setenv("INGESTION_DROPZONE_BUCKET", "my-landing")
        monkeypatch.setenv("INGESTION_DROPZONE_SECRET", "s3cret")
        cfg = IngestionConfig()
        assert cfg.dropzone_bucket == "my-landing"
        assert cfg.dropzone_secret == "s3cret"


class TestAllowedPathsMigration:
    def test_new_env_var_wins(self, monkeypatch):
        monkeypatch.setenv("INGESTION_ALLOWED_PATHS", "/a,/b")
        monkeypatch.setenv("CATALYST_ALLOWED_INGESTION_PATHS", "/legacy")
        assert IngestionConfig().allowed_paths == ["/a", "/b"]

    def test_legacy_env_var_fallback(self, monkeypatch):
        monkeypatch.delenv("INGESTION_ALLOWED_PATHS", raising=False)
        monkeypatch.setenv("CATALYST_ALLOWED_INGESTION_PATHS", "/legacy,/paths")
        assert IngestionConfig().allowed_paths == ["/legacy", "/paths"]

    def test_whitespace_stripped(self, monkeypatch):
        monkeypatch.setenv("INGESTION_ALLOWED_PATHS", " /a , /b ")
        assert IngestionConfig().allowed_paths == ["/a", "/b"]


class TestAccessor:
    def test_get_ingestion_config(self):
        from config.settings import get_ingestion_config

        cfg = get_ingestion_config()
        assert isinstance(cfg, IngestionConfig)

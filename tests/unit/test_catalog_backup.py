"""Tests for CatalogBackupService listing behaviour.

Regression coverage for the operability bug where ``GET /config/catalog-backup/``
returned HTTP 500: the service eagerly created its backup directory in the
constructor, so building the service on a read-only / unprovisioned filesystem
raised OSError and took down every backup endpoint — including the read-only
``list_backups``. The fix makes directory creation lazy (write-time only) and
returns an empty list when the directory does not exist yet.
"""

from unittest.mock import MagicMock

import pytest

import core.catalog_backup as backup_mod
from core.catalog_backup import CatalogBackupService


def _service():
    return CatalogBackupService(MagicMock(), "postgresql://ignored")


def test_construction_does_not_create_backup_dir(tmp_path, monkeypatch):
    # Point BACKUP_DIR at a path that does not exist yet.
    target = tmp_path / "does-not-exist" / "catalog"
    monkeypatch.setattr(backup_mod, "BACKUP_DIR", target)

    # Constructing the service must not touch the filesystem (the old eager
    # mkdir here is what 500'd on a read-only root FS).
    _service()
    assert not target.exists()


def test_list_backups_empty_when_dir_missing(tmp_path, monkeypatch):
    target = tmp_path / "missing" / "catalog"
    monkeypatch.setattr(backup_mod, "BACKUP_DIR", target)

    result = _service().list_backups()

    assert result.total == 0
    assert result.backups == []
    # listing must not create the directory as a side effect
    assert not target.exists()


def test_list_backups_returns_existing_backup_files(tmp_path, monkeypatch):
    target = tmp_path / "catalog"
    target.mkdir(parents=True)
    (target / "catalog_backup_20260101_120000.json.enc").write_bytes(b"x" * 32)
    monkeypatch.setattr(backup_mod, "BACKUP_DIR", target)

    result = _service().list_backups()

    assert result.total == 1
    assert result.backups[0].filename == "catalog_backup_20260101_120000.json.enc"


def test_ensure_backup_dir_raises_valueerror_on_unwritable(tmp_path, monkeypatch):
    # A file where the directory should be → mkdir fails → clear ValueError,
    # not an opaque OSError bubbling up as a 500.
    blocker = tmp_path / "blocker"
    blocker.write_text("not a dir")
    monkeypatch.setattr(backup_mod, "BACKUP_DIR", blocker / "catalog")

    with pytest.raises(ValueError, match="not writable"):
        _service()._ensure_backup_dir()

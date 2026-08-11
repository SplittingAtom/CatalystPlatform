"""Connector-token encryption (CAT-163, spec §3.2, D9)."""

import base64
import os
from unittest.mock import MagicMock, patch

import pytest

from core.ingestion_secrets import (
    MASK,
    decrypt_token,
    encrypt_token,
    is_encrypted,
    mask_job_config,
    resolve_app_token,
    resolve_secrets,
    verify_startup_key_presence,
    wrap_secret,
)

KEY = base64.urlsafe_b64encode(b"k" * 32).decode()


@pytest.fixture
def with_key(monkeypatch):
    monkeypatch.setenv("STORAGE_ENCRYPTION_KEY", KEY)


@pytest.fixture
def without_key(monkeypatch):
    monkeypatch.delenv("STORAGE_ENCRYPTION_KEY", raising=False)


class TestRoundTrip:
    def test_encrypt_decrypt(self, with_key):
        token = encrypt_token("secret-ha-token")
        assert token.startswith("v1:gcm1:")
        assert is_encrypted(token)
        assert decrypt_token(token) == "secret-ha-token"

    def test_plaintext_passthrough_with_warning(self, with_key, caplog):
        import logging

        with caplog.at_level(logging.WARNING):
            assert decrypt_token("plain-token") == "plain-token"
        assert "plaintext" in caplog.text.lower()

    def test_no_key_stores_plaintext_with_warning(self, without_key, caplog):
        import logging

        with caplog.at_level(logging.WARNING):
            assert encrypt_token("x") == "x"
        assert "PLAINTEXT" in caplog.text

    def test_encrypted_without_key_raises(self, with_key, monkeypatch):
        token = encrypt_token("x")
        monkeypatch.delenv("STORAGE_ENCRYPTION_KEY")
        from core.compute.env_crypto import DecryptionError

        with pytest.raises(DecryptionError):
            decrypt_token(token)


class TestResolveAppToken:
    def test_prefers_encrypted(self, with_key):
        config = {
            "app_token_enc": encrypt_token("real"),
            "app_token": "stale-plain",
        }
        assert resolve_app_token(config) == "real"

    def test_legacy_plaintext_accepted_with_warning(self, with_key, caplog):
        import logging

        with caplog.at_level(logging.WARNING):
            assert resolve_app_token({"app_token": "legacy"}) == "legacy"
        assert "PLAINTEXT" in caplog.text

    def test_absent_returns_none(self, with_key):
        assert resolve_app_token({}) is None


class TestMasking:
    def test_tokens_masked_never_ciphertext(self, with_key):
        config = {
            "app_token_enc": encrypt_token("s"),
            "app_token": "plain",
            "source_url": "http://x",
            "nested": {"password": {"__enc__": encrypt_token("p")}},
        }
        masked = mask_job_config(config)
        assert masked["app_token_enc"] == MASK
        assert masked["app_token"] == MASK
        assert masked["source_url"] == "http://x"
        assert masked["nested"]["password"] == MASK
        assert "gcm1" not in str(masked)


class TestGenericEnvelope:
    def test_wrap_and_resolve(self, with_key):
        config = {"db": {"password": wrap_secret("pw")}, "host": "h"}
        resolved = resolve_secrets(config)
        assert resolved["db"]["password"] == "pw"
        assert resolved["host"] == "h"


class TestStartupCheck:
    def test_fails_when_encrypted_tokens_and_no_key(self, without_key):
        conn = MagicMock()
        cur = MagicMock()
        cur.fetchone.return_value = (2,)
        conn.cursor.return_value.__enter__ = MagicMock(return_value=cur)
        conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        with patch("psycopg2.connect", return_value=conn):
            with pytest.raises(RuntimeError, match="2 scheduled job"):
                verify_startup_key_presence("postgresql://x")

    def test_passes_with_key(self, with_key):
        verify_startup_key_presence("postgresql://x")  # no DB touch needed

    def test_db_error_never_blocks_boot(self, without_key):
        with patch("psycopg2.connect", side_effect=RuntimeError("down")):
            verify_startup_key_presence("postgresql://x")


class TestMigrationScript:
    def test_idempotent_encryption(self, with_key):
        from scripts.encrypt_connector_tokens import plan_updates

        rows = [
            ("id1", {"app_token": "plain", "source_type": "application"}),
            ("id2", {"app_token_enc": encrypt_token("done")}),
            ("id3", {"source_type": "api"}),
        ]
        updates = plan_updates(rows)
        assert len(updates) == 1
        job_id, new_config = updates[0]
        assert job_id == "id1"
        assert "app_token" not in new_config
        assert is_encrypted(new_config["app_token_enc"])
        # second pass over the migrated shape: nothing to do
        assert plan_updates([("id1", new_config)]) == []


class TestJobModelMasking:
    def test_serialized_job_masks_tokens(self, with_key):
        from tests.unit.test_ingestion_events import _make_job

        job = _make_job({
            "source_type": "application",
            "app_token_enc": encrypt_token("secret"),
            "app_token": "legacy-plain",
            "target_table": "c.n.t",
            "write_mode": "upsert",
        })
        dumped = job.model_dump(mode="json")
        assert dumped["config"]["app_token_enc"] == MASK
        assert dumped["config"]["app_token"] == MASK
        assert "gcm1" not in str(dumped)
        # in-process access unmasked
        assert job.config["app_token"] == "legacy-plain"

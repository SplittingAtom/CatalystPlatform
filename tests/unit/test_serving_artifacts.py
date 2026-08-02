"""Artifact staging + key layout for Model Serving (services/serving/artifacts.py)."""

import hashlib
import io

import pytest

from services.serving.artifacts import (ArtifactTooLargeError, artifact_key,
                                        stage_upload)
from services.serving.keys_repository import hash_key, mint_raw_key


class TestArtifactKey:
    def test_layout(self):
        assert (artifact_key("acme", "churn", "risk-model", 3)
                == "acme/churn/risk-model/v3/model.tar.gz")


class TestStageUpload:
    def test_stages_with_hash_and_size(self, tmp_path):
        payload = b"x" * 10_000
        staged = stage_upload(io.BytesIO(payload), max_bytes=1_000_000)
        try:
            assert staged.size == len(payload)
            assert staged.sha256 == hashlib.sha256(payload).hexdigest()
            with open(staged.path, "rb") as f:
                assert f.read() == payload
        finally:
            staged.cleanup()

    def test_cap_enforced(self):
        with pytest.raises(ArtifactTooLargeError):
            stage_upload(io.BytesIO(b"x" * 2048), max_bytes=1024)

    def test_cleanup_removes_file(self):
        import os
        staged = stage_upload(io.BytesIO(b"abc"), max_bytes=100)
        staged.cleanup()
        assert not os.path.exists(staged.path)
        staged.cleanup()  # idempotent


class TestKeyMinting:
    def test_shape_and_hash(self):
        raw, prefix = mint_raw_key()
        assert raw.startswith("csk_")
        assert raw.startswith(prefix + "_")
        assert len(raw) > len(prefix) + 20
        assert hash_key(raw) == hashlib.sha256(raw.encode()).hexdigest()

    def test_unique(self):
        raws = {mint_raw_key()[0] for _ in range(50)}
        assert len(raws) == 50

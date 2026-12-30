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


class _FakeS3:
    """The two calls delete_prefix may make; DeleteObjects is absent on
    purpose (the live MinIO refuses it, CAT-405)."""

    def __init__(self, keys, refuse=()):
        self.keys, self.refuse, self.deleted = dict.fromkeys(keys, 3), set(refuse), []

    def get_paginator(self, name):
        assert name == "list_objects_v2"
        s3 = self

        class _Pages:
            def paginate(self, Bucket, Prefix):
                found = [{"Key": k, "Size": v} for k, v in sorted(s3.keys.items())
                         if k.startswith(Prefix)]
                yield {"Contents": found[:2]}
                yield {"Contents": found[2:]} if found[2:] else {}
        return _Pages()

    def delete_object(self, Bucket, Key):
        if Key in self.refuse:
            raise RuntimeError("AccessDenied")
        self.deleted.append(Key)
        self.keys.pop(Key, None)


def _store(s3):
    from services.serving.artifacts import ArtifactStore
    store = ArtifactStore.__new__(ArtifactStore)
    store._s3, store._bucket = s3, "serving"
    return store


class TestDeletePrefix:
    KEYS = ["w/p/m/v1/model.tar.gz", "w/p/m/v2/model.tar.gz", "w/p/m/v3/model.tar.gz",
            "w/p/m-two/v1/model.tar.gz"]

    def test_removes_every_key_one_at_a_time_and_only_under_the_prefix(self):
        s3 = _FakeS3(self.KEYS)
        assert _store(s3).delete_prefix("w/p/m/") == 3
        assert list(s3.keys) == ["w/p/m-two/v1/model.tar.gz"]

    def test_a_refused_key_raises_and_a_repeat_finishes(self):
        from services.serving.artifacts import ArtifactDeleteError
        s3 = _FakeS3(self.KEYS, refuse=["w/p/m/v2/model.tar.gz"])
        with pytest.raises(ArtifactDeleteError) as e:
            _store(s3).delete_prefix("w/p/m/")
        assert list(e.value.failed) == ["w/p/m/v2/model.tar.gz"]
        assert "AccessDenied" in e.value.failed["w/p/m/v2/model.tar.gz"]
        s3.refuse.clear()
        assert _store(s3).delete_prefix("w/p/m/") == 1
        assert _store(s3).delete_prefix("w/p/m/") == 0  # nothing left: still fine

    def test_a_key_still_listed_after_its_delete_counts_as_failed(self):
        from services.serving.artifacts import ArtifactDeleteError
        s3 = _FakeS3(self.KEYS)
        s3.delete_object = lambda Bucket, Key: None  # answers OK, removes nothing
        with pytest.raises(ArtifactDeleteError) as e:
            _store(s3).delete_prefix("w/p/m/")
        assert len(e.value.failed) == 3

    def test_an_empty_prefix_is_refused(self):
        with pytest.raises(ValueError):
            _store(_FakeS3(self.KEYS)).delete_prefix("")


class TestOrphanPrefixes:
    def test_lists_only_prefixes_without_a_model(self):
        from services.serving.orphan_artifacts import orphan_prefixes
        keys = [("w/p/gone/v1/model.tar.gz", 10), ("w/p/gone/v2/model.tar.gz", 5),
                ("w/p/kept/v1/model.tar.gz", 7), ("w/p/kept-not/v1/model.tar.gz", 1),
                ("stray.txt", 2)]
        assert orphan_prefixes(keys, [("w", "p", "kept")]) == {
            "w/p/gone/": (2, 15), "w/p/kept-not/": (1, 1), "stray.txt": (1, 2)}

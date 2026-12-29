"""CAT-374: the nightly database backup's store step, against a stand-in S3."""

import importlib.util
import io
import json
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

DIR = Path(__file__).resolve().parents[2] / "k8s/data/db-backup"
spec = importlib.util.spec_from_file_location("db_backup", DIR / "backup.py")
backup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(backup)

NOW = datetime(2026, 12, 29, 2, 40, tzinfo=timezone.utc)
PASS = "a-long-passphrase-for-the-tests"


class FakeS3:
    def __init__(self):
        self.o = {}

    def put_object(self, Bucket, Key, Body):
        self.o[Key] = Body

    def get_object(self, Bucket, Key):
        return {"Body": io.BytesIO(self.o[Key])}

    def delete_object(self, Bucket, Key):
        del self.o[Key]

    def get_paginator(self, _):
        class P:
            def paginate(_, Bucket, Prefix):
                keys = sorted(k for k in self.o if k.startswith(Prefix))
                for i in range(0, len(keys), 2):  # two keys a page
                    yield {"Contents": [{"Key": k} for k in keys[i:i + 2]]}

        return P()


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(backup, "ITERATIONS", 1000)


@pytest.fixture
def s3():
    return FakeS3()


@pytest.fixture
def store(s3):
    return backup.Store(s3, "b", "catalyst", PASS)


@pytest.fixture
def work(tmp_path):
    (tmp_path / "a.dump").write_bytes(b"secret rows" * 50)
    (tmp_path / "count.txt").write_text("317\n")
    return tmp_path


def test_a_set_comes_back_as_it_went_in_and_is_stored_encrypted(store, s3, work, tmp_path_factory):
    name = store.upload(work, NOW)
    assert not any(b"secret rows" in v for v in s3.o.values())
    out = tmp_path_factory.mktemp("out")
    assert store.fetch("latest", out) == name == "20261229T024000Z"
    assert {p.name: p.read_bytes() for p in out.iterdir()} == {p.name: p.read_bytes() for p in work.iterdir()}


@pytest.mark.skipif(not shutil.which("openssl"), reason="needs openssl")
def test_openssl_alone_opens_a_file(monkeypatch, tmp_path):
    (tmp_path / "f").write_bytes(backup.encrypt(b"rows", PASS))
    r = subprocess.run(
        ["openssl", "enc", "-d", "-aes-256-cbc", "-pbkdf2", "-iter", "1000", "-pass", f"pass:{PASS}", "-in", str(tmp_path / "f")],
        capture_output=True, check=True,
    )
    assert r.stdout == b"rows"


def test_a_failed_upload_is_not_a_complete_set(store, s3, work):
    real = s3.get_object
    s3.get_object = lambda **k: {"Body": io.BytesIO(backup.encrypt(b"other", PASS))}
    with pytest.raises(ValueError, match="did not read back"):
        store.upload(work, NOW)
    s3.get_object = real
    assert store.sets() == []
    with pytest.raises(ValueError, match="no complete backup"):
        store.fetch("latest", work)


def test_an_empty_dump_fails(store, work):
    (work / "b.dump").write_bytes(b"")
    with pytest.raises(ValueError, match="empty"):
        store.upload(work, NOW)


def test_nothing_to_back_up_fails(store, tmp_path):
    with pytest.raises(ValueError, match="nothing"):
        store.upload(tmp_path, NOW)


def test_a_changed_file_is_not_restored(store, s3, work, tmp_path):
    name = store.upload(work, NOW)
    s3.o[f"catalyst/{name}/a.dump.enc"] = backup.encrypt(b"tampered", PASS)
    with pytest.raises(ValueError, match="manifest"):
        store.fetch(name, tmp_path)


def test_prune_keeps_the_recent_the_minimum_and_everything_that_is_not_ours(store, s3, work):
    for d in (100, 90, 40, 29, 0):
        store.upload(work, NOW - timedelta(days=d))
    s3.o["catalyst/20200101T000000Z/a.dump.enc"] = b"left by a run that failed"
    s3.o["catalyst/notes.txt"] = s3.o["other/20200101T000000Z/manifest.json"] = b"not a backup"
    gone = store.prune(NOW, keep_days=30, keep_min=3)
    assert gone == ["20200101T000000Z", "20260920T024000Z", "20260930T024000Z"]
    assert len(store.sets()) == 3
    assert {"catalyst/notes.txt", "other/20200101T000000Z/manifest.json"} <= set(s3.o)


def test_prune_never_empties_the_store(store, work):
    store.upload(work, NOW - timedelta(days=400))
    assert store.prune(NOW, 1, 1) == [] and len(store.sets()) == 1
    with pytest.raises(ValueError):
        store.prune(NOW, 0, 0)


@pytest.mark.parametrize("prefix,passphrase", [("", PASS), ("/", PASS), ("catalyst", "short")])
def test_unsafe_settings_are_refused(s3, prefix, passphrase):
    with pytest.raises(ValueError):
        backup.Store(s3, "b", prefix, passphrase)


def test_a_set_name_cannot_leave_the_prefix(store, tmp_path):
    with pytest.raises(ValueError, match="not the name"):
        store.fetch("../other", tmp_path)


def test_each_server_is_dumped_by_its_own_version():
    job = yaml.safe_load((DIR / "cronjob.yaml").read_text())
    pod = job["spec"]["jobTemplate"]["spec"]["template"]["spec"]
    k8s = DIR.parents[1]
    for init, manifest in (("dump-catalog", "data/postgres.yaml"), ("dump-app", "system/supabase-db.yaml")):
        image = next(c["image"] for c in pod["initContainers"] if c["name"] == init)
        assert f"image: {image}" in (k8s / manifest).read_text()

"""The S3 drop-zone (CAT-167) on a real Postgres, and end to end on a real MinIO.

The Postgres tests need ``AUTH_TEST_DATABASE_URL`` (see oauth_support.py). The end
to end ones also need a MinIO server binary in ``DROPZONE_TEST_MINIO``: they start
it, point its webhook at the real app and run the real worker and Iceberg catalog.
"""

from __future__ import annotations

import io
import os
import socket
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

import pytest

import config.settings as settings
import core.db_pool as db_pool
import core.ingestion_dropzone as dz
import core.scheduler.broker as broker_module
from tests.integration.oauth_support import DB, ROOT, _connect, _run_script, fresh_database

pytestmark = pytest.mark.skipif(not DB, reason="AUTH_TEST_DATABASE_URL not set")

MINIO = os.environ.get("DROPZONE_TEST_MINIO")
MIGRATION = ROOT / "docker/supabase/migrations/add_dropzone.sql"
TARGET = dz.Target("sales", "raw", "orders")
BUCKET = "catalyst-landing"
SECRET = "dropzone-test-secret"
SCHEMA = """
    SELECT indexdef FROM pg_indexes WHERE indexname LIKE '%dropzone%'
    UNION ALL SELECT pg_get_constraintdef(oid) FROM pg_constraint
        WHERE conrelid = 'public.dropzone_rules'::regclass
    UNION ALL SELECT column_name || data_type || is_nullable || coalesce(column_default, '')
        FROM information_schema.columns WHERE table_name = 'dropzone_rules'
    ORDER BY 1
"""


@pytest.fixture
def database(monkeypatch):
    with fresh_database("dropzone_t") as url:
        # storage_buckets.category exists only as a migration, not in init/
        _run_script(_connect(url).cursor(), ROOT / "docker/supabase/migrations/add_storage_category.sql")
        pool = db_pool.ConnectionPoolManager()
        pool._build_app_db_uri = lambda: url
        monkeypatch.setattr(db_pool, "_pool_manager", pool)
        monkeypatch.setattr(settings, "_build_config_db_uri", lambda: url)
        yield url
        pool.close_all()


@pytest.fixture
def sql(database):
    conn = _connect(database)
    cur = conn.cursor()

    def run(statement, *params):
        cur.execute(statement, params or None)
        return cur.fetchall() if cur.description else None

    yield run
    conn.close()


def test_migration_matches_the_fresh_install_and_repeats(sql, database):
    fresh = sql(SCHEMA)
    assert sql("SELECT enabled FROM public.feature_flags WHERE flag_key = 'dropzone_enabled'") == [(False,)]
    sql("DROP TABLE public.dropzone_rules")
    sql("DROP INDEX public.idx_scheduled_jobs_dropzone_target")
    sql("UPDATE public.feature_flags SET enabled = TRUE WHERE flag_key = 'dropzone_enabled'")
    cur = _connect(database).cursor()
    _run_script(cur, MIGRATION)
    _run_script(cur, MIGRATION)
    assert sql(SCHEMA) == fresh
    assert sql("SELECT enabled FROM public.feature_flags WHERE flag_key = 'dropzone_enabled'") == [(True,)]


def test_replicas_racing_on_a_new_table_make_one_job(sql, database):
    barrier = threading.Barrier(8)

    def ensure(_):
        barrier.wait()
        return dz.DropzoneRepository(database, use_pool=False).ensure_job(TARGET).id

    with ThreadPoolExecutor(8) as pool:
        ids = set(pool.map(ensure, range(8)))
    assert len(ids) == 1
    assert sql("SELECT count(*), min(status::text) FROM scheduled_jobs") == [(1, "enabled")]


def test_rules_and_waiting_runs(sql, database):
    repo = dz.DropzoneRepository(database)
    assert repo.get_rule(TARGET) == dz.Rule()
    sql("INSERT INTO public.dropzone_rules (target_table, mode, file_format, delimiter) VALUES (%s, 'upsert', 'csv', '|')",
        TARGET.identifier)
    assert repo.get_rule(TARGET) == dz.Rule(mode="upsert", file_format="csv", delimiter="|")

    job = repo.ensure_job(TARGET).id
    assert not repo.run_is_waiting(job)
    queue = broker_module.PostgreSQLBroker(database)
    queue.enqueue("scheduler", {"job_id": job}, delay_seconds=60)
    assert not repo.run_is_waiting(job)  # a delayed retry must not hold up a new file
    queue.enqueue("scheduler", {"job_id": job})
    assert repo.run_is_waiting(job)
    queue.dequeue("scheduler")
    assert not repo.run_is_waiting(job)  # already started: it may have listed before the file landed


# ---- end to end -------------------------------------------------------------


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _eventually(check, seconds=20):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = check()
        if value:
            return value
        time.sleep(0.1)
    raise AssertionError("timed out")


@pytest.fixture
def lake(database, sql, monkeypatch, tmp_path):
    """MinIO -> webhook -> the real app -> queue, with a real catalog beside it."""
    if not MINIO:
        pytest.skip("DROPZONE_TEST_MINIO not set")
    import boto3
    import uvicorn

    import api.middleware.auth as authmod
    from api.main import app
    from core.catalog import Catalog

    s3_port, api_port = _free_port(), _free_port()
    endpoint = f"http://127.0.0.1:{s3_port}"

    url = urlsplit(database)
    cfg = settings.get_settings()
    for name, value in dict(pg_host=url.hostname, pg_port=url.port, pg_database=url.path[1:],
                            pg_user=url.username, pg_password=url.password).items():
        monkeypatch.setattr(cfg.catalog, name, value)
    for config in (cfg.s3, settings.S3Config):
        for name, value in dict(endpoint=endpoint, access_key="testaccess", secret_key="testsecret1",
                                bucket="data", region="us-east-1").items():
            monkeypatch.setattr(config, name, value)
    monkeypatch.setattr(settings.S3Config.__init__, "__defaults__",
                        (endpoint, "testaccess", "testsecret1", "data", "us-east-1"))
    monkeypatch.setattr(cfg.ingestion, "dropzone_secret", SECRET)
    monkeypatch.setattr(cfg.ingestion, "dropzone_bucket", BUCKET)
    monkeypatch.setattr(authmod, "is_auth_enabled", lambda: True)
    monkeypatch.setattr(broker_module, "get_broker", lambda: broker_module.PostgreSQLBroker(database))
    monkeypatch.setattr("core.scheduler.tasks.get_broker", lambda: broker_module.PostgreSQLBroker(database))
    monkeypatch.setattr(settings, "is_feature_enabled", lambda k, strict=False: k == dz.FEATURE_FLAG)

    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=api_port, log_level="warning", lifespan="off"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    _eventually(lambda: server.started)

    minio = subprocess.Popen(
        [MINIO, "server", str(tmp_path / "s3"), "--address", f"127.0.0.1:{s3_port}", "--console-address", "127.0.0.1:0"],
        env={"HOME": str(tmp_path), "PATH": "/usr/bin", "MINIO_ROOT_USER": "testaccess", "MINIO_ROOT_PASSWORD": "testsecret1",
             "MINIO_NOTIFY_WEBHOOK_ENABLE_CATALYST": "on",
             "MINIO_NOTIFY_WEBHOOK_ENDPOINT_CATALYST": f"http://127.0.0.1:{api_port}/ingest/events/s3",
             "MINIO_NOTIFY_WEBHOOK_AUTH_TOKEN_CATALYST": SECRET},
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        client = boto3.client("s3", endpoint_url=endpoint, region_name="us-east-1",
                              aws_access_key_id="testaccess", aws_secret_access_key="testsecret1")

        def up():
            try:
                return client.list_buckets()
            except Exception:
                return None

        _eventually(up)
        client.create_bucket(Bucket="data")
        client.create_bucket(Bucket=BUCKET)
        client.put_bucket_notification_configuration(Bucket=BUCKET, NotificationConfiguration={
            "QueueConfigurations": [{
                "QueueArn": "arn:minio:sqs::CATALYST:webhook", "Events": ["s3:ObjectCreated:*"],
                "Filter": {"Key": {"FilterRules": [{"Name": "prefix", "Value": "landing/"}]}}}]})
        catalog = Catalog()
        catalog.create_namespace("sales")
        catalog.create_namespace("sales.raw")
        yield client, catalog
    finally:
        minio.terminate()
        minio.wait(10)
        server.should_exit = True
        thread.join(10)


@pytest.fixture
def work():
    from core.scheduler.tasks import process_queue

    def once():
        results = _eventually(process_queue)
        assert results[0]["success"], results
        return results[0]["output"]
    return once


def _rows(catalog, table="sales.raw.orders"):
    return sorted(catalog.catalog.load_table(table).scan().to_arrow().to_pylist(), key=str)


def test_drop_a_file_and_it_becomes_a_table(lake, work, sql):
    client, catalog = lake
    client.put_object(Bucket=BUCKET, Key="landing/sales/raw/orders/jan (1)+é.csv", Body=b"Order ID,Item\n1,pen\n2,ink\n")
    output = work()
    assert output["rows_ingested"] == 2 and output["failed_files"] == []
    assert _rows(catalog) == [{"order_id": 1, "item": "pen"}, {"order_id": 2, "item": "ink"}]

    # The same content again: MinIO notifies, nothing is queued, nothing is loaded.
    client.put_object(Bucket=BUCKET, Key="landing/sales/raw/orders/jan (1)+é.csv", Body=b"Order ID,Item\n1,pen\n2,ink\n")
    # A marker proves the notification before it has been handled.
    client.put_object(Bucket=BUCKET, Key="landing/sales/raw/orders/feb.csv", Body=b"Order ID,Item\n3,cap\n")
    assert [f["path"] for f in work()["files"]] == ["landing/sales/raw/orders/feb.csv"]
    assert len(_rows(catalog)) == 3
    assert sql("SELECT count(*) FROM scheduled_jobs") == [(1,)]


def test_unknown_catalog_and_oversize_leave_the_object_in_place(lake, work, sql, monkeypatch):
    client, catalog = lake
    failures = []
    monkeypatch.setattr("core.ingestion.publish_ingestion_event",
                        lambda event, table, **kw: failures.append((event, table)))
    client.put_object(Bucket=BUCKET, Key="landing/slaes/raw/orders/a.csv", Body=b"x\n1\n")
    _eventually(lambda: failures)
    assert failures == [("ingestion.failed", "slaes.raw.orders")]
    assert sql("SELECT count(*) FROM scheduled_jobs") == [(0,)]
    assert sql("SELECT count(*) FROM dramatiq_queue") == [(0,)]

    monkeypatch.setattr(settings.get_settings().ingestion, "max_upload_mb", 1)
    client.put_object(Bucket=BUCKET, Key="landing/sales/raw/orders/big.csv", Body=io.BytesIO(b"x\n" + b"1\n" * 700_000))
    assert "1 MB limit" in work()["failed_files"][0]["reason"]
    assert not catalog.table_exists("sales.raw.orders")

    keys = {o["Key"] for o in client.list_objects_v2(Bucket=BUCKET)["Contents"]}
    assert keys == {"landing/slaes/raw/orders/a.csv", "landing/sales/raw/orders/big.csv"}

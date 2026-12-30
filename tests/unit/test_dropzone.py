"""S3 drop-zone (CAT-167): prefix mapping, the webhook, and the standing job."""

import gzip
import io
import json
from types import SimpleNamespace
from unittest.mock import MagicMock
from urllib.parse import quote_plus

import pyarrow as pa
import pytest
from botocore.exceptions import ClientError
from fastapi import HTTPException
from fastapi.testclient import TestClient

import config.settings as settings
import core.ingestion as ingestion
import core.ingestion_dropzone as dz
import core.scheduler.incremental as incremental
import core.scheduler.tasks as tasks
from core.scheduler.executors import JobExecutionError, execute_job_by_type

KEY = "landing/sales/raw/orders/a.csv"
TARGET = dz.Target("sales", "raw", "orders")
JOB = "11111111-1111-1111-1111-111111111111"
SECRET = "s3cret-é"


def live_catalog():
    names = {(): [("sales",), ("catalyst",)], ("sales",): [("sales", "raw")],
             ("catalyst",): [("catalyst", "system")]}
    catalog = MagicMock()
    catalog.catalog.list_namespaces.side_effect = lambda ns=(): names[ns]
    return catalog


@pytest.fixture
def failures(monkeypatch):
    seen = []
    monkeypatch.setattr(ingestion, "publish_ingestion_event",
                        lambda event, table, **kw: seen.append((event, table, kw.get("error"))))
    return seen


@pytest.fixture
def queued(monkeypatch):
    seen = []
    monkeypatch.setattr(tasks, "queue_job", lambda job_id, **kw: seen.append(job_id))
    return seen


# ---- mapping ----------------------------------------------------------------


@pytest.mark.parametrize("key", [
    "landing/sales/raw/orders/", "landing/sales/raw/a.csv", "landing/sales/raw/orders/x/a.csv",
    "processed/sales/raw/orders/a.csv", "landing/../raw/orders/a.csv", "landing/Sales/raw/orders/a.csv",
    "landing/sales/raw/or.ders/a.csv", "/landing/sales/raw/orders/a.csv", "a.csv", "",
])
def test_other_keys_map_to_nothing(key):
    with pytest.raises(dz.UnknownPrefixError):
        dz.target_for_key(key)


def test_prefix_maps_to_table():
    assert dz.target_for_key(KEY) == TARGET
    assert KEY.startswith(TARGET.prefix)


@pytest.mark.parametrize("identifier, reason", [
    ("slaes.raw.orders", "Unknown catalog"),
    ("sales.rwa.orders", "Unknown namespace"),
    ("catalyst.system.events", "reserved"),
])
def test_target_must_exist_and_not_be_reserved(identifier, reason):
    with pytest.raises(dz.UnknownPrefixError, match=reason):
        dz.check_target_exists(dz.Target.parse(identifier), live_catalog())


# ---- webhook ----------------------------------------------------------------


def event(key=KEY, etag="e1", bucket="catalyst-landing", name="s3:ObjectCreated:Put"):
    return {"eventName": name, "s3": {"bucket": {"name": bucket},
                                      "object": {"key": quote_plus(key), "eTag": etag}}}


class FakeRepo:
    def __init__(self, ledger=None, status="enabled", waiting=False):
        self.job = dz.StandingJob(JOB, status, ledger or {})
        self.waiting, self.active = waiting, False
        self.ensured = []

    def ensure_job(self, target):
        self.ensured.append(target)
        return self.job

    def run_is_waiting(self, job_id):
        return self.waiting

    def run_is_active(self, job_id):
        return self.active


@pytest.fixture
def hook(monkeypatch, queued, failures):
    """POST to the real app, with auth on."""
    import api.middleware.auth as authmod
    import core.catalog
    from api.main import app

    repo = FakeRepo()
    cfg = SimpleNamespace(dropzone_secret=SECRET, dropzone_bucket="catalyst-landing")
    monkeypatch.setattr("api.routes.ingestion.get_ingestion_config", lambda: cfg)
    monkeypatch.setattr(authmod, "is_auth_enabled", lambda: True)
    flags = {dz.FEATURE_FLAG: True}
    monkeypatch.setattr(settings, "is_feature_enabled", lambda k, strict=False: flags.get(k, False))
    monkeypatch.setattr(dz, "get_dropzone_repository", lambda: repo)
    monkeypatch.setattr(core.catalog, "Catalog", live_catalog)
    client = TestClient(app, raise_server_exceptions=False)

    def post(*records, body=None, headers=None):
        if headers is None:
            headers = {"Authorization": f"Bearer {SECRET}".encode()}
        return client.post("/ingest/events/s3", headers=headers,
                           content=body if body is not None else json.dumps({"Records": records}))

    post.repo, post.cfg, post.flags = repo, cfg, flags
    return post


def test_object_in_a_valid_prefix_is_queued_not_ingested(hook, queued, monkeypatch):
    monkeypatch.setattr(dz.DropzoneStore, "from_settings", MagicMock(side_effect=AssertionError))
    response = hook(event(), event("landing/sales/raw/orders/b c+d.csv"))
    assert response.status_code == 200
    assert response.json()["queued"] == ["sales.raw.orders"]
    assert queued == [JOB]  # one run covers both objects


@pytest.mark.parametrize("headers", [
    {}, {"Authorization": "Bearer nope"}, {"Authorization": "Bearer "}, {"X-Dropzone-Secret": ""},
    {"X-Dropzone-Secret": "nope", "Authorization": f"Bearer {SECRET}".encode()},
])
def test_bad_secret_is_401(hook, queued, headers):
    assert hook(event(), headers=headers).status_code == 401
    assert queued == []


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer "}, {"X-Dropzone-Secret": ""}])
def test_unset_secret_refuses_everything(hook, headers):
    hook.cfg.dropzone_secret = ""
    assert hook(event(), headers=headers).status_code == 401


def test_secret_header_for_other_senders(hook):
    assert hook(event(), headers={"X-Dropzone-Secret": SECRET.encode()}).status_code == 200


@pytest.mark.parametrize("key, reason", [
    ("landing/slaes/raw/orders/a.csv", "Unknown catalog"),
    ("landing/a.csv", "is not landing/"),
])
def test_unknown_prefix_fails_the_object_and_nothing_else(hook, queued, failures, key, reason):
    response = hook(event(key), event())
    assert response.status_code == 200
    assert reason in response.json()["rejected"][0]["reason"]
    assert [f[0] for f in failures] == ["ingestion.failed"]
    assert key in failures[0][2]
    assert hook.repo.ensured == [TARGET]
    assert queued == [JOB]


def test_duplicates_are_absorbed(hook, queued):
    hook.repo.job.ledger[KEY] = {"etag": "e1", "status": "processed"}
    assert hook(event()).json()["duplicates"] == 1
    assert queued == []
    assert hook(event(etag="e2")).json()["queued"] == ["sales.raw.orders"]


def test_failed_object_put_back_is_queued(hook, queued):
    hook.repo.job.ledger[KEY] = {"etag": "e1", "status": "failed"}
    hook(event())
    assert queued == [JOB]


def test_a_waiting_run_or_paused_job_is_not_queued_again(hook, queued):
    hook.repo.waiting = True
    assert hook(event()).json()["waiting"] == ["sales.raw.orders"]
    hook.repo.job = dz.StandingJob(JOB, "paused", {})
    assert hook(event()).json()["paused"] == ["sales.raw.orders"]
    assert queued == []


def test_other_buckets_events_and_folders_are_ignored(hook, queued):
    response = hook(event(bucket="data"), event(name="s3:ObjectRemoved:Delete"),
                    event("landing/sales/raw/orders/"))
    assert response.status_code == 200
    assert queued == [] and hook.repo.ensured == []


@pytest.mark.parametrize("body", [
    "", "nope", "[]", "{}", '{"Records": 1}', '{"Records": [1]}', '{"Records": [{"eventName": "x"}]}',
    '{"Records": [{"eventName": 1, "s3": {"bucket": {"name": "b"}, "object": {"key": "k"}}}]}',
    pytest.param("[" * 200_000, id="deeply-nested"),
])
def test_malformed_payload_is_400(hook, body):
    assert hook(body=body).status_code == 400


def test_oversized_payload_is_413(hook):
    assert hook(body=b" " * (1024 * 1024 + 1)).status_code == 413


def test_flag_off_does_nothing(hook, queued):
    hook.flags[dz.FEATURE_FLAG] = False
    assert hook(event()).json() == {"status": "disabled"}
    assert queued == []


def test_queue_failure_asks_for_redelivery(hook, monkeypatch):
    monkeypatch.setattr(dz, "get_dropzone_repository", MagicMock(side_effect=RuntimeError("db down")))
    response = hook(event())
    assert response.status_code == 503
    assert "db down" not in response.text


# ---- the standing job -------------------------------------------------------


class FakeS3:
    """Just enough of a boto3 client; objects are {key: (bytes, etag, modified)}."""

    def __init__(self, **objects):
        self.objects = objects
        self.on_get = self.on_copy = lambda key: None
        self.receipts = {}

    def put(self, name, body, etag=None, modified=1):
        self.objects[TARGET.prefix + name] = (body, etag or f"{hash(body)}", modified)

    def get_paginator(self, _):
        import datetime as dt

        def paginate(Bucket, Prefix, Delimiter=None):
            yield {"Contents": [
                {"Key": k, "ETag": f'"{e}"', "Size": len(b), "LastModified": dt.datetime(2027, 1, 1, 0, 0, m)}
                for k, (b, e, m) in self.objects.items() if k.startswith(Prefix)]}
            yield {}
        return SimpleNamespace(paginate=paginate)

    def get_object(self, Bucket, Key, IfMatch):
        self.on_get(Key)
        raw = io.BytesIO(self._match(Key, IfMatch))
        return {"Body": SimpleNamespace(iter_chunks=lambda n: iter(lambda: raw.read(n), b""), close=raw.close)}


    def _match(self, key, etag):
        body, current, _ = self.objects.get(key, (b"", None, 0))
        if current != etag:
            raise ClientError({"Error": {}, "ResponseMetadata": {"HTTPStatusCode": 412 if current else 404}}, "Get")
        return body

    def head_object(self, Bucket, Key, IfMatch):
        self._match(Key, IfMatch)
        return {"ContentType": "text/csv", "Metadata": {"source": "till-4", "catalyst-reason": "old"}}

    def copy(self, source, bucket, key, ExtraArgs, Config):
        self.on_copy(key)
        assert ExtraArgs["MetadataDirective"] == "REPLACE" and ExtraArgs["ContentType"] == "text/csv"
        self.objects[key] = (self._match(source["Key"], ExtraArgs["CopySourceIfMatch"]), "copy", 50)
        self.receipts[key] = ExtraArgs["Metadata"]

    def delete_object(self, Bucket, Key):
        del self.objects[Key]

    def names(self, folder):
        return sorted(k.rsplit("/", 1)[1] for k in self.objects if k.startswith(folder + "/"))


@pytest.fixture
def run(monkeypatch, failures, queued):
    s3, writes, state, rule = FakeS3(), [], {"state": {}, "version": 0}, {"rule": dz.Rule()}

    def write(catalog, table, df, mode, **kw):
        if run.write_error:
            raise run.write_error
        writes.append((table, mode, df.to_pydict()))
        return ingestion.WriteResult(rows=df.num_rows, mode=mode, snapshot_id=77)

    def cas(_, __, new, version):
        if version != state["version"]:
            return False
        state.update(state=json.loads(json.dumps(new)), version=version + 1)
        return True

    monkeypatch.setattr(ingestion, "write_dataframe", write)
    monkeypatch.setattr(incremental, "read_job_state", lambda *_: (state["state"], state["version"]))
    monkeypatch.setattr(incremental, "cas_update_job_state", cas)
    monkeypatch.setattr(settings, "is_feature_enabled", lambda k, strict=False: run.flag)
    repo = SimpleNamespace(get_rule=lambda t: rule["rule"])
    job = SimpleNamespace(id=JOB, config={"source_type": "dropzone", "target_table": TARGET.identifier,
                                          "write_mode": "overwrite"})

    def run():
        return dz.run_dropzone_job(job, store=dz.DropzoneStore(s3, "catalyst-landing"),
                                   catalog=live_catalog(), repo=repo)

    run.flag, run.write_error, run.job = True, None, job
    run.s3, run.writes, run.rule, run.state = s3, writes, rule, state
    run.ledger = lambda: state["state"].get("processed", {})
    return run


def test_files_load_oldest_first_and_only_once(run):
    run.s3.put("b.csv", b"Order ID,x\n2,b\n", modified=1)
    run.s3.put("a.csv.gz", gzip.compress(b"Order ID,x\n1,a\n"), modified=2)
    run.s3.put("c.csv", b'{"order_id": 3}\n', modified=3)
    output = run()
    assert output["rows_ingested"] == 3
    # the mode is the rule's (append), whatever the job's config says
    assert [(w[1], w[2]["order_id"]) for w in run.writes] == [("append", [2]), ("append", [1]), ("append", [3])]
    assert run()["files"] == [] and len(run.writes) == 3


def test_replaced_content_loads_and_touched_content_does_not(run):
    run.s3.put("a.csv", b"x\n1\n", etag="e1")
    run()
    run.s3.put("a.csv", b"x\n1\n", etag="e1", modified=9)
    run()
    assert len(run.writes) == 1
    run.s3.put("a.csv", b"x\n2\n", etag="e2", modified=9)
    run()
    assert len(run.writes) == 2


def test_file_that_lands_during_the_run_is_covered(run):
    run.s3.put("a.csv", b"x\n1\n")
    run.s3.on_get = lambda key: key.endswith("a.csv") and run.s3.put("late.csv", b"x\n2\n", modified=5)
    assert [f["path"] for f in run()["files"]] == [TARGET.prefix + "a.csv", TARGET.prefix + "late.csv"]


def test_file_replaced_after_listing_loads_the_new_content_once(run):
    run.s3.put("a.csv", b"x\n1\n", etag="e1")
    run.s3.on_get = lambda key: run.s3.put("a.csv", b"x\n2\n", etag="e2", modified=5)
    run()
    assert [w[2]["x"] for w in run.writes] == [[2]]


@pytest.mark.parametrize("name, body, reason", [
    ("bad.parquet", b"PAR1 not really parquet", "Cannot read"),
    ("bad.csv.gz", b"\x1f\x8b\x08 broken", "Cannot read"),
    ("empty.csv", b"", "Cannot read"),
    ("notes.txt", b"hello", "Unsupported file format"),
    ("twice.csv", b"Order ID,order_id\n1,2\n", "not unique"),
])
def test_bad_file_is_recorded_and_does_not_stop_the_rest(run, failures, name, body, reason):
    run.s3.put(name, body, etag="bad", modified=1)
    run.s3.put("good.csv", b"x\n1\n", modified=2)
    output = run()
    assert reason in output["failed_files"][0]["reason"]
    assert len(run.writes) == 1
    assert [f[0] for f in failures] == ["ingestion.failed"] and name in failures[0][2]
    run()
    assert len(failures) == 1  # not tried again...
    run.s3.put(name, body, etag="bad", modified=30)
    run()
    assert len(failures) == 2  # ...until it is put back


def test_upload_size_limit_applies(run, monkeypatch):
    monkeypatch.setenv("INGESTION_MAX_UPLOAD_MB", "1")
    monkeypatch.setattr(settings, "get_ingestion_config", settings.IngestionConfig)
    run.s3.put("big.csv", b"x\n" + b"1\n" * (600 * 1024))
    run.s3.on_get = lambda key: pytest.fail("an oversized object must not be downloaded")
    assert "1 MB limit" in run()["failed_files"][0]["reason"]
    assert run.writes == []


def test_declared_size_is_not_trusted(run):
    from core.ingestion_uploads import UploadTooLargeError

    run.s3.put("a.csv", b"x" * 100, etag="e")
    store = dz.DropzoneStore(run.s3, "b")
    with pytest.raises(UploadTooLargeError):
        store.download(dz.LandingObject(TARGET.prefix + "a.csv", "e", 1, ""), 50)


@pytest.mark.parametrize("error", [
    ingestion.UpsertKeyError("no keys"), ingestion.SchemaDriftError("drift", [], [], []),
    pa.ArrowInvalid("no cast"),
])
def test_data_errors_are_final(run, error):
    run.s3.put("a.csv", b"x\n1\n")
    run.write_error = error
    assert run()["failed_files"]
    assert run.ledger()[TARGET.prefix + "a.csv"]["status"] == "failed"


def test_other_errors_fail_the_run_and_retry(run, failures):
    run.s3.put("a.csv", b"x\n1\n")
    run.write_error = OSError("storage is away")
    with pytest.raises(JobExecutionError, match="storage is away"):
        run()
    assert len(failures) == 1 and run.s3.names("landing") == ["a.csv"]
    for _ in range(dz.MAX_STARTS + 1):  # an outage is not the file's fault
        with pytest.raises(JobExecutionError):
            run()
    run.write_error = None
    assert run()["rows_ingested"] == 1


def test_rule_sets_mode_format_and_delimiter(run):
    run.rule["rule"] = dz.Rule(mode="upsert", file_format="csv", delimiter="|")
    run.s3.put("export.dat", b"x|y\n1|2\n")
    run()
    assert run.writes == [(TARGET.identifier, "upsert", {"x": [1], "y": [2]})]


def test_long_run_hands_over_instead_of_hitting_the_timeout(run, monkeypatch, queued):
    monkeypatch.setattr(dz, "MAX_RUN_SECONDS", -1)
    run.s3.put("a.csv", b"x\n1\n")
    assert run()["continues"] is True
    assert queued == [JOB] and run.writes == []


def test_ledger_keeps_everything_present_and_bounds_the_rest(run, monkeypatch):
    monkeypatch.setattr(dz, "MAX_ABSENT_ENTRIES", 1)
    for n in "abc":
        run.s3.put(f"{n}.csv", f"x\n{ord(n)}\n".encode())
    run()
    assert len(run.ledger()) == 3
    run.s3.put("d.csv", b"x\n9\n")
    run()
    assert TARGET.prefix + "d.csv" in run.ledger() and len(run.ledger()) == 2


# ---- moves and receipts -----------------------------------------------------


def test_landing_empties_into_processed_and_failed_with_receipts(run):
    run.s3.put("good.csv", b"x\n1\n2\n")
    run.s3.put("bad.parquet", b"PAR1 n\xc3\xb6")
    run()
    assert run.s3.names("landing") == []
    good, bad = "processed/sales/raw/orders/good.csv", "failed/sales/raw/orders/bad.parquet"
    # the sender's own metadata stays, an old receipt does not
    assert run.s3.receipts[good] == {"source": "till-4", "catalyst-rows": "2", "catalyst-snapshot": "77"}
    assert run.s3.receipts[bad]["catalyst-reason"].startswith("Cannot read the file")
    assert all(v.isascii() and "\n" not in v for v in run.s3.receipts[bad].values())


def test_retry_by_moving_back_from_failed(run):
    run.write_error = ingestion.SchemaDriftError("drift", [], [], [])
    run.s3.put("a.csv", b"x\n1\n", etag="e")
    run()
    assert run.s3.names("failed") == ["a.csv"]
    run.write_error = None
    run.s3.put("a.csv", b"x\n1\n", etag="e", modified=40)
    assert run()["rows_ingested"] == 1
    assert run.s3.names("processed") == ["a.csv"]


def test_failed_move_is_retried_without_loading_again(run):
    run.s3.put("a.csv", b"x\n1\n")

    def down(key):
        raise OSError("storage is away")

    run.s3.on_copy = down
    with pytest.raises(JobExecutionError, match="not moved"):
        run()
    run.s3.on_copy = lambda key: None
    run()
    assert len(run.writes) == 1 and run.s3.names("processed") == ["a.csv"]
    assert run.s3.receipts["processed/sales/raw/orders/a.csv"]["catalyst-rows"] == "1"


@pytest.mark.parametrize("when", ["before the copy", "after the copy"])
def test_new_file_under_the_same_name_is_not_deleted(run, when):
    run.s3.put("a.csv", b"x\n1\n", etag="e1")

    def replace(key):
        run.s3.on_copy = lambda key: None
        run.s3.put("a.csv", b"x\n2\n", etag="e2", modified=9)

    if when == "after the copy":
        real = run.s3.copy

        def copy(*args, **kwargs):
            run.s3.copy = real
            real(*args, **kwargs)
            run.s3.put("a.csv", b"x\n2\n", etag="e2", modified=9)
        run.s3.copy = copy
    else:
        run.s3.on_copy = replace
    run()
    assert [w[2]["x"] for w in run.writes] == [[1], [2]]
    assert run.s3.names("landing") == []


def test_file_that_kills_the_worker_is_given_up_on(run, monkeypatch):
    class Killed(BaseException):
        pass

    def die(*args, **kwargs):
        raise Killed

    run.s3.put("huge.csv", b"x\n1\n", modified=1)
    run.s3.put("next.csv", b"x\n2\n", modified=2)
    with monkeypatch.context() as m:
        m.setattr(ingestion, "write_dataframe", die)
        for _ in range(dz.MAX_STARTS):
            with pytest.raises(Killed):
                run()
    output = run()
    assert "stopped 3 times" in output["failed_files"][0]["reason"]
    assert run.s3.names("failed") == ["huge.csv"] and run.s3.names("processed") == ["next.csv"]


# ---- sweep ------------------------------------------------------------------


def _sweep(run, repo, minutes):
    import datetime as dt

    now = dt.datetime(2027, 1, 1, tzinfo=dt.timezone.utc) + dt.timedelta(minutes=minutes)
    return dz.sweep(store=dz.DropzoneStore(run.s3, "b"), catalog=live_catalog(), repo=repo, now=now)


@pytest.fixture
def aware(monkeypatch):
    """The fake listing uses naive times; real S3 ones carry a timezone."""
    real = dz.DropzoneStore._list

    def listed(self, **where):
        for o in real(self, **where):
            yield dz.LandingObject(o.key, o.etag, o.size, o.last_modified + "+00:00")
    monkeypatch.setattr(dz.DropzoneStore, "_list", listed)


def test_sweep_queues_missed_files_even_with_loaded_content(run, aware, queued):
    run.s3.put("a.csv", b"x\n1\n", etag="e1")
    repo = FakeRepo({KEY: {"etag": "e1", "status": "processed"}})
    assert _sweep(run, repo, 0.5) == {}  # the notification gets a chance first
    assert _sweep(run, repo, 5)["queued"] == ["sales.raw.orders"]
    assert queued == [JOB]
    repo.active = True
    assert _sweep(run, repo, 5)["queued"] == []


def test_sweep_announces_a_stray_file_once(run, aware, failures, queued):
    run.s3.objects["landing/stray.csv"] = (b"x", "e", 0)
    for minutes in (5, 5 + dz.SWEEP_MINUTES, 5 + 2 * dz.SWEEP_MINUTES):
        assert _sweep(run, FakeRepo(), minutes)["rejected"]
    assert len(failures) == 1 and queued == []
    assert "landing/stray.csv" in run.s3.objects


def test_sweep_does_nothing_with_the_flag_off(run):
    run.flag = False
    assert dz.sweep(store=None) == {"skipped": True}


def test_cron_scheduler_sweeps_and_survives_a_failure(monkeypatch):
    import core.scheduler.cron_scheduler as cron

    calls = MagicMock(side_effect=[None, RuntimeError("no bucket")])
    monkeypatch.setattr(dz, "sweep", calls)
    monkeypatch.setattr(cron, "get_app_db_uri", lambda: "postgresql://x")
    scheduler = cron.CronScheduler(check_interval=300)
    scheduler.start()
    try:
        assert scheduler._scheduler.get_job(scheduler.DROPZONE_SWEEP_JOB_ID)
    finally:
        scheduler.stop()
    scheduler._sweep_dropzone()
    scheduler._sweep_dropzone()
    assert calls.call_count == 2


def test_flag_off_skips_the_run(run):
    run.flag = False
    run.s3.put("a.csv", b"x\n1\n")
    assert run()["skipped"] is True and run.writes == []


def test_scheduler_routes_the_job_here(monkeypatch):
    from models.scheduler import JobType

    monkeypatch.setattr(dz, "run_dropzone_job", lambda job: {"rows_ingested": 7})
    job = SimpleNamespace(id=JOB, name="j", job_type=JobType.INGESTION, config={"source_type": "dropzone"})
    assert execute_job_by_type(job).output == {"rows_ingested": 7}


def test_people_cannot_write_dropzone_jobs():
    from api.routes.scheduler import reject_dropzone_config

    reject_dropzone_config({"source_type": "api"}, None)
    for configs in ([{"source_type": "dropzone"}], [{"source_type": "dropzone"}, {}]):
        with pytest.raises(HTTPException) as refused:
            reject_dropzone_config(*configs)
        assert refused.value.status_code == 400

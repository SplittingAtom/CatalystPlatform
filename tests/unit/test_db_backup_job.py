"""The Databases panel shows and starts the nightly backup job (CAT-375)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient
from kubernetes_asyncio import client as k8s
from kubernetes_asyncio.client.exceptions import ApiException

from api.middleware.auth import get_current_user
from api.routes import databases
from core import db_backup_job

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 12, 31, 12, 0, tzinfo=timezone.utc)
UID = "cron-uid"


def job(name, *, condition=None, minutes=0, owner=UID, manual=False):
    at = NOW + timedelta(minutes=minutes)
    conditions = [k8s.V1JobCondition(type=condition, status="True", last_transition_time=at)] if condition else None
    return k8s.V1Job(
        metadata=k8s.V1ObjectMeta(
            name=name, creation_timestamp=at, annotations={db_backup_job.MANUAL: "manual"} if manual else None,
            owner_references=[k8s.V1OwnerReference(api_version="batch/v1", kind="CronJob", name="db-backup", uid=owner)]),
        status=k8s.V1JobStatus(start_time=at, conditions=conditions,
                               completion_time=at if condition == "Complete" else None))


class FakeBatch:
    def __init__(self, jobs=(), *, read_error=None, create_error=None, last=None):
        self.jobs, self.read_error, self.create_error, self.created = list(jobs), read_error, create_error, []
        self.cron = k8s.V1CronJob(
            metadata=k8s.V1ObjectMeta(name="db-backup", uid=UID),
            spec=k8s.V1CronJobSpec(schedule="40 2 * * *", time_zone="Etc/UTC", job_template=k8s.V1JobTemplateSpec(
                spec=k8s.V1JobSpec(backoff_limit=2, template=k8s.V1PodTemplateSpec()))),
            status=k8s.V1CronJobStatus(last_successful_time=last))

    async def read_namespaced_cron_job(self, name, namespace):
        assert (name, namespace) == ("db-backup", "catalyst")
        if self.read_error:
            raise ApiException(status=self.read_error)
        return self.cron

    async def list_namespaced_job(self, namespace):
        return SimpleNamespace(items=self.jobs)

    async def create_namespaced_job(self, namespace, body):
        if self.create_error:
            raise ApiException(status=self.create_error)
        self.created.append(body)
        return k8s.V1Job(metadata=body.metadata, spec=body.spec, status=k8s.V1JobStatus())


@pytest.fixture
def client(monkeypatch):
    def build(batch):
        async def api():
            return batch, "catalyst"
        monkeypatch.setattr(db_backup_job, "_api", api)
        app = FastAPI()
        app.include_router(databases.router)
        user = SimpleNamespace(id=uuid4(), is_super_admin=True)
        app.dependency_overrides[get_current_user] = lambda: user
        for dep in databases.ADMIN:
            app.dependency_overrides[dep.dependency] = lambda: user
        return TestClient(app), user
    return build


def test_status_lists_the_runs_of_this_job_newest_first(client):
    batch = FakeBatch([job("old", condition="Complete"), job("bad", condition="Failed", minutes=5),
                       job("other", condition="Complete", minutes=9, owner="someone-else"),
                       job("now", minutes=10, manual=True)], last=NOW - timedelta(days=1))
    body = client(batch)[0].get("/databases/backups").json()
    assert [(r["name"], r["status"], r["manual"]) for r in body["runs"]] == [
        ("now", "running", True), ("bad", "failed", False), ("old", "succeeded", False)]
    assert body["available"] and body["schedule"] == "40 2 * * *"
    assert datetime.fromisoformat(body["last_success_at"]) == NOW      # the newer of the two


@pytest.mark.parametrize("code", [404, 403])
def test_without_the_job_the_panel_offers_nothing(client, code):
    c, _ = client(FakeBatch(read_error=code))
    body = c.get("/databases/backups").json()
    assert body["available"] is False and body["reason"]
    assert c.post("/databases/backups").status_code == 503


def test_start_makes_a_job_from_the_cronjob_that_its_history_limit_removes(client):
    batch = FakeBatch([job("old", condition="Complete")])
    c, user = client(batch)
    response = c.post("/databases/backups")
    assert response.status_code == 202 and response.json()["status"] == "running" and response.json()["manual"]
    [made] = batch.created
    assert made.spec is batch.cron.spec.job_template.spec
    [owner] = made.metadata.owner_references
    assert owner.uid == UID and owner.controller
    assert made.metadata.annotations[db_backup_job.STARTED_BY] == str(user.id)


def test_one_backup_at_a_time(client):
    batch = FakeBatch([job("now")])
    assert client(batch)[0].post("/databases/backups").status_code == 409 and not batch.created
    assert client(FakeBatch(create_error=409))[0].post("/databases/backups").status_code == 409


def test_nothing_is_offered_that_the_image_cannot_do():
    """ac-1: no pg_dump, no psql, no file in the container."""
    paths = {(m, r.path) for r in databases.router.routes for m in r.methods}
    assert paths == {("GET", "/databases/status"), ("GET", "/databases/backups"), ("POST", "/databases/backups")}
    source = (ROOT / "api/routes/databases.py").read_text()
    assert "subprocess" not in source and "pg_dump" not in source


def test_the_api_may_read_only_the_backup_cronjob():
    role, binding = yaml.safe_load_all((ROOT / "k8s/data/db-backup/rbac.yaml").read_text())
    assert role["rules"] == [{"apiGroups": ["batch"], "resources": ["cronjobs"],
                              "resourceNames": [db_backup_job.CRONJOB], "verbs": ["get"]}]
    api = next(d for d in yaml.safe_load_all((ROOT / "k8s/system/api.yaml").read_text()) if d and d["kind"] == "Deployment")
    assert binding["subjects"][0]["name"] == api["spec"]["template"]["spec"]["serviceAccountName"]

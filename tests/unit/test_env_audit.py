"""Env-var audit events + metadata-only audit rows (WS spec 2e20b90c,
tickets 706bcaeb + d6e93d6f). The uniform rule: NEVER emit or store a value."""

import base64
import dataclasses
from datetime import datetime, timezone
from uuid import uuid4

import pytest

import core.event_publishers as pub
from core.compute.config import get_compute_settings
from core.compute.env_service import EnvVarService
from models.env_vars import EnvScopeLevel, EnvVar, EnvVarCreate, EnvVarType, EnvVarUpdate

_WRAP = base64.b64encode(b"\x09" * 32).decode()


# ---- publish_envvar_event: metadata only ----------------------------------


def test_publish_envvar_event_carries_metadata_not_value(monkeypatch):
    captured = {}

    def fake_safe_publish(stream, envelope):
        captured["stream"] = stream
        captured["envelope"] = envelope

    monkeypatch.setattr(pub, "_safe_publish", fake_safe_publish)
    pub.publish_envvar_event(
        "compute.envvar.created",
        scope_level="workspace",
        scope_ref="acme",
        key="API_HOST",
        var_type="secret",
        user_id="u1",
        user_email="al@x.com",
    )
    env = captured["envelope"]
    assert captured["stream"] == "events:compute"
    assert env.event_type == "compute.envvar.created"
    assert env.data == {
        "scope_level": "workspace",
        "scope_ref": "acme",
        "key": "API_HOST",
        "type": "secret",
    }
    # the uniform rule: no value ever
    assert "value" not in env.data


# ---- service emits event + writes audit row -------------------------------


class _Repo:
    def __init__(self):
        self.rows = {}
        self.audits = []

    def count_in_scope(self, *_):
        return 0

    def log_audit(self, *, actor_id, action, scope_level, scope_ref, key, var_type):
        self.audits.append((action, key, scope_level.value, scope_ref, var_type.value))

    def create(self, *, scope_level, scope_ref, key, var_type, value, ciphertext, description, actor_id):
        rid = uuid4()
        row = EnvVar(
            id=rid, scope_level=scope_level, scope_ref=scope_ref, key=key, type=var_type,
            value=None if var_type == EnvVarType.SECRET else value,
            is_set=True, enabled=True, description=description, created_by=actor_id,
            updated_by=actor_id, created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )
        self.rows[rid] = row
        return row

    def get(self, env_id):
        return self.rows.get(env_id)

    def update(self, env_id, **_):
        return self.rows[env_id]

    def delete(self, env_id):
        return self.rows.pop(env_id, None) is not None


def _svc():
    settings = dataclasses.replace(get_compute_settings(), env_wrapping_key=_WRAP)
    return EnvVarService(_Repo(), settings)


def _events(monkeypatch):
    calls = []
    monkeypatch.setattr(
        pub, "publish_envvar_event", lambda et, **kw: calls.append((et, kw))
    )
    return calls


def test_create_emits_event_and_audit(monkeypatch):
    calls = _events(monkeypatch)
    svc = _svc()
    svc.create(
        EnvVarCreate(scope_level=EnvScopeLevel.PLATFORM, key="K", value="v"),
        actor_id=uuid4(), actor_email="al@x.com",
    )
    assert calls[0][0] == "compute.envvar.created"
    assert calls[0][1]["key"] == "K" and calls[0][1]["scope_level"] == "platform"
    assert svc._repo.audits[0][0] == "created"


def test_delete_emits_deleted_event(monkeypatch):
    calls = _events(monkeypatch)
    svc = _svc()
    row = svc.create(
        EnvVarCreate(scope_level=EnvScopeLevel.PLATFORM, key="K", value="v"),
        actor_id=uuid4(),
    )
    calls.clear()
    svc.delete(row.id, actor_id=uuid4(), actor_email="al@x.com")
    assert calls[0][0] == "compute.envvar.deleted"
    assert ("deleted", "K", "platform", None, "plain") in svc._repo.audits


def test_audit_rows_carry_no_value():
    svc = _svc()
    svc.create(
        EnvVarCreate(scope_level=EnvScopeLevel.PLATFORM, key="TOKEN", type=EnvVarType.SECRET, value="s3cr3t"),
        actor_id=uuid4(),
    )
    # audit tuples are (action, key, level, scope_ref, type) — no value field
    for entry in svc._repo.audits:
        assert "s3cr3t" not in entry


# ---- provisioner aggregated injected event --------------------------------


def test_emit_injected_carries_keys_not_values(monkeypatch):
    from core.compute.provisioner import WorkspaceProvisioner

    calls = []
    monkeypatch.setattr(
        pub, "publish_compute_event",
        lambda et, slug, wid, **kw: calls.append((et, slug, kw)),
    )
    p = WorkspaceProvisioner(repository=object(), k8s=object(), settings=get_compute_settings())
    wid = uuid4()
    p._emit_injected("ws-1", wid, uuid4(), ["A_KEY", "B_KEY"])
    et, slug, kw = calls[0]
    assert et == "compute.envvar.injected" and slug == "ws-1"
    assert kw["data"]["keys"] == ["A_KEY", "B_KEY"]
    assert "values" not in kw["data"]

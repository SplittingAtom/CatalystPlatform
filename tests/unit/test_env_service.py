"""EnvVarService orchestration (WS spec 2e20b90c): validation + envelope
encryption + resolver + persistence, over an in-memory fake repository."""

import base64
import dataclasses
from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest

from core.compute.config import get_compute_settings
from core.compute.env_errors import (
    CapExceededError,
    ReservedKeyError,
    SecretStorageDisabledError,
)
from core.compute.env_repository import RawChainRow
from core.compute.env_service import SECRET_MASK, EnvVarService
from models.env_vars import (
    EnvScopeLevel,
    EnvVar,
    EnvVarCreate,
    EnvVarType,
    EnvVarUpdate,
)

_WRAP = base64.b64encode(b"\x07" * 32).decode()


def _settings(**over):
    return dataclasses.replace(
        get_compute_settings(),
        env_wrapping_key=over.get("env_wrapping_key", _WRAP),
        env_per_level_cap=over.get("env_per_level_cap", 100),
        env_value_max_bytes=over.get("env_value_max_bytes", 32768),
        env_key_max_len=over.get("env_key_max_len", 128),
    )


class FakeRepo:
    """In-memory stand-in for EnvVarRepository."""

    def _to_model(self, r: dict) -> EnvVar:
        is_secret = r["type"] == "secret"
        return EnvVar(
            id=UUID(r["id"]),
            scope_level=EnvScopeLevel(r["scope_level"]),
            scope_ref=r["scope_ref"],
            key=r["key"],
            type=EnvVarType(r["type"]),
            value=None if is_secret else r["value"],
            is_set=(r["ciphertext"] is not None) if is_secret else (r["value"] is not None),
            enabled=r["enabled"],
            description=r["description"],
            created_by=UUID(r["created_by"]) if r["created_by"] else None,
            updated_by=UUID(r["updated_by"]) if r["updated_by"] else None,
            created_at=r["created_at"],
            updated_at=r["updated_at"],
        )

    def __init__(self):
        self._rows: dict[str, dict] = {}
        self.audits: list[dict] = []

    def log_audit(self, *, actor_id, action, scope_level, scope_ref, key, var_type):
        self.audits.append(
            {"action": action, "key": key, "level": scope_level.value,
             "scope_ref": scope_ref, "type": var_type.value}
        )

    def count_in_scope(self, scope_level, scope_ref):
        return sum(
            1
            for r in self._rows.values()
            if r["scope_level"] == scope_level.value and r["scope_ref"] == scope_ref
        )

    def create(self, *, scope_level, scope_ref, key, var_type, value, ciphertext, description, actor_id):
        rid = str(uuid4())
        now = datetime.now(timezone.utc)
        self._rows[rid] = {
            "id": rid,
            "scope_level": scope_level.value,
            "scope_ref": scope_ref,
            "key": key,
            "type": var_type.value,
            "value": None if var_type == EnvVarType.SECRET else value,
            "ciphertext": ciphertext,
            "enabled": True,
            "description": description,
            "created_by": str(actor_id) if actor_id else None,
            "updated_by": str(actor_id) if actor_id else None,
            "created_at": now,
            "updated_at": now,
        }
        return self._to_model(self._rows[rid])

    def get(self, env_id):
        r = self._rows.get(str(env_id))
        return self._to_model(r) if r else None

    def update(self, env_id, *, value=None, ciphertext=None, enabled=None, description=None, set_value=False, actor_id=None):
        r = self._rows[str(env_id)]
        if set_value:
            if r["type"] == "secret":
                r["ciphertext"] = ciphertext
            else:
                r["value"] = value
        if enabled is not None:
            r["enabled"] = enabled
        if description is not None:
            r["description"] = description
        return self._to_model(r)

    def delete(self, env_id):
        return self._rows.pop(str(env_id), None) is not None

    def list_owned(self, scope_level, scope_ref):
        return [
            self._to_model(r)
            for r in self._rows.values()
            if r["scope_level"] == scope_level.value and r["scope_ref"] == scope_ref
        ]

    def fetch_chain(self, workspace, project_ref):
        out = []
        for r in self._rows.values():
            keep = (
                r["scope_level"] == "platform"
                or (r["scope_level"] == "workspace" and r["scope_ref"] == workspace)
                or (r["scope_level"] == "project" and r["scope_ref"] == project_ref)
            )
            if keep:
                out.append(
                    RawChainRow(
                        scope_level=r["scope_level"],
                        scope_ref=r["scope_ref"],
                        key=r["key"],
                        type=r["type"],
                        value=r["value"],
                        enabled=r["enabled"],
                        ciphertext=r["ciphertext"],
                    )
                )
        return out


def _svc(**over):
    return EnvVarService(FakeRepo(), _settings(**over))


def _mk(scope_level, key, value, *, scope_ref=None, type=EnvVarType.PLAIN):
    return EnvVarCreate(
        scope_level=scope_level, scope_ref=scope_ref, key=key, type=type, value=value
    )


def test_create_plain_and_list():
    svc = _svc()
    svc.create(_mk(EnvScopeLevel.WORKSPACE, "API_HOST", "ws.example", scope_ref="acme"), actor_id=uuid4())
    rows = svc.list_owned(EnvScopeLevel.WORKSPACE, "acme")
    assert len(rows) == 1 and rows[0].value == "ws.example"


def test_reserved_key_rejected():
    with pytest.raises(ReservedKeyError):
        _svc().create(_mk(EnvScopeLevel.PLATFORM, "CATALYST_API_KEY", "x"), actor_id=uuid4())


def test_per_level_cap_enforced():
    svc = _svc(env_per_level_cap=1)
    svc.create(_mk(EnvScopeLevel.PLATFORM, "A", "1"), actor_id=uuid4())
    with pytest.raises(CapExceededError):
        svc.create(_mk(EnvScopeLevel.PLATFORM, "B", "2"), actor_id=uuid4())


def test_secret_is_masked_in_reads_but_injectable():
    svc = _svc()
    svc.create(
        _mk(EnvScopeLevel.PROJECT, "TOKEN", "s3cr3t", scope_ref="acme/web", type=EnvVarType.SECRET),
        actor_id=uuid4(),
    )
    # never returned as plaintext
    row = svc.list_owned(EnvScopeLevel.PROJECT, "acme/web")[0]
    assert row.type == EnvVarType.SECRET and row.value is None and row.is_set is True
    # but injectable — decrypts to the original
    plain, secret = svc.resolve_for_injection("acme", "acme/web")
    assert secret == {"TOKEN": "s3cr3t"} and plain == {}


def test_secret_create_without_wrapping_key_disabled():
    svc = _svc(env_wrapping_key="")
    with pytest.raises(SecretStorageDisabledError):
        svc.create(
            _mk(EnvScopeLevel.PLATFORM, "TOKEN", "x", type=EnvVarType.SECRET),
            actor_id=uuid4(),
        )


def test_workspace_var_appears_in_project_injection():
    svc = _svc()
    svc.create(_mk(EnvScopeLevel.WORKSPACE, "SHARED", "ws-val", scope_ref="acme"), actor_id=uuid4())
    plain, _ = svc.resolve_for_injection("acme", "acme/web")
    assert plain == {"SHARED": "ws-val"}


def test_project_overrides_workspace_in_injection():
    svc = _svc()
    svc.create(_mk(EnvScopeLevel.WORKSPACE, "K", "ws-val", scope_ref="acme"), actor_id=uuid4())
    svc.create(_mk(EnvScopeLevel.PROJECT, "K", "proj-val", scope_ref="acme/web"), actor_id=uuid4())
    plain, _ = svc.resolve_for_injection("acme", "acme/web")
    assert plain == {"K": "proj-val"}


def test_effective_shows_provenance_masking_and_system_tier():
    svc = _svc()
    svc.create(_mk(EnvScopeLevel.WORKSPACE, "K", "ws-val", scope_ref="acme"), actor_id=uuid4())
    svc.create(_mk(EnvScopeLevel.PROJECT, "K", "proj-val", scope_ref="acme/web"), actor_id=uuid4())
    svc.create(
        _mk(EnvScopeLevel.PROJECT, "TOKEN", "s3cr3t", scope_ref="acme/web", type=EnvVarType.SECRET),
        actor_id=uuid4(),
    )
    eff = svc.build_effective("acme", "acme/web")
    by_key = {e.key: e for e in eff.entries}

    k = by_key["K"]
    assert k.value == "proj-val" and k.source.level.value == "project"
    assert [s.level.value for s in k.shadows] == ["workspace"]

    tok = by_key["TOKEN"]
    assert tok.value == SECRET_MASK  # masked, never plaintext

    # system tier appears by name, marked system-managed, no value
    assert "OPENAI_API_KEY" in by_key
    assert by_key["OPENAI_API_KEY"].system_managed is True
    assert by_key["OPENAI_API_KEY"].value is None


def test_disabled_row_drops_out_of_injection():
    svc = _svc()
    v = svc.create(_mk(EnvScopeLevel.PLATFORM, "K", "on"), actor_id=uuid4())
    svc.update(v.id, EnvVarUpdate(enabled=False), actor_id=uuid4())
    plain, _ = svc.resolve_for_injection("acme", "acme/web")
    assert "K" not in plain

"""CAT-370: every configuration route carries a guard, and none shows a secret.

The first half is table-driven over the routers' real routes, so a new route
cannot ship without an entry here (and therefore without a guard). The second
half sends requests, with a stand-in repository.
"""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from api.middleware.permissions import require_auth
from api.routes import config, config_v2
from core.config_repository import ConfigRepository
from models.auth import AccessLevel, CurrentUser, PermissionMatrix
from models.config import AuditLogItem, ConfigHistoryItem, FeatureFlag

R, C = AccessLevel.READER, AccessLevel.CONTRIBUTOR
SIGNED_IN = "signed in"
NOW = datetime(2026, 12, 28, tzinfo=timezone.utc)

EXPECTED = {
    ("GET", "/config"): R,
    ("PUT", "/config/s3"): C,
    ("POST", "/config/s3/test"): C,
    ("GET", "/config/postgres/status"): R,
    ("GET", "/config/env"): R,
    ("GET", "/config/v2"): R,
    ("POST", "/config/v2"): C,
    ("GET", "/config/v2/status"): R,
    ("GET", "/config/v2/status/sources"): R,
    ("POST", "/config/v2/reload"): C,
    ("GET", "/config/v2/flags"): R,
    ("POST", "/config/v2/flags"): C,
    ("GET", "/config/v2/flags/{key}"): SIGNED_IN,
    ("PUT", "/config/v2/flags/{key}"): C,
    ("POST", "/config/v2/flags/{key}/toggle"): C,
    ("DELETE", "/config/v2/flags/{key}"): C,
    ("GET", "/config/v2/audit"): R,
    ("GET", "/config/v2/{key:path}"): R,
    ("PUT", "/config/v2/{key:path}"): C,
    ("DELETE", "/config/v2/{key:path}"): C,
    ("GET", "/config/v2/{key:path}/history"): R,
    ("GET", "/config/v2/{key:path}/version/{version}"): R,
    ("POST", "/config/v2/{key:path}/rollback"): C,
}


def _guard(route):
    for sub in route.dependant.dependencies:
        if sub.call is require_auth:
            return SIGNED_IN
        if getattr(sub.call, "guard_module", None) == "configurations":
            return sub.call.guard_level
    return None


def test_every_route_has_the_guard_the_table_gives_it():
    found = {
        (m, r.path): _guard(r)
        for router in (config.router, config_v2.router)
        for r in router.routes
        if isinstance(r, APIRoute)
        for m in r.methods
    }
    assert found == EXPECTED


def _user(level=None, *, super_admin=False) -> CurrentUser:
    return CurrentUser(
        id=UUID("11111111-1111-1111-1111-111111111111"),
        supabase_id=None,
        email="test@example.com",
        display_name="Test",
        role=None,
        groups=[],
        is_super_admin=super_admin,
        effective_permissions=PermissionMatrix({"configurations": level} if level else {}),
        is_service_account=False,
    )


def _flag(key="gists_enabled", enabled=True) -> FeatureFlag:
    return FeatureFlag(id=1, flag_key=key, enabled=enabled, description=None, metadata={}, created_at=NOW, updated_at=NOW)


@pytest.fixture
def repo():
    r = MagicMock()
    r.get_flag.return_value = None
    r.get_all.return_value = []
    r.get_all_flags.return_value = []
    r.create_flag.side_effect = lambda f, **_: _flag(f.flag_key)
    r.update_flag.side_effect = lambda k, *_a, **_: _flag(k)
    r.toggle_flag.side_effect = lambda k, **_: _flag(k)
    r.delete_flag.return_value = True
    return r


@pytest.fixture
def call(repo):
    """Send one request as somebody, with authentication on."""
    app = FastAPI()
    app.include_router(config.router)
    app.include_router(config_v2.router)
    who = {}

    @app.middleware("http")
    async def sign_in(request, call_next):
        request.state.user = who["user"]
        return await call_next(request)

    registry = SimpleNamespace(module_keys=lambda: {"configurations"})
    with (
        patch("api.middleware.permissions.is_auth_enabled", return_value=True),
        patch("api.middleware.permissions._log_permission_denied"),
        patch("core.module_registry.get_module_registry", return_value=registry),
        patch("core.event_publishers.publish_config_event"),
        patch.object(config_v2, "get_repository", return_value=repo),
        patch.object(config_v2, "_invalidate_auth_flag_cache"),
    ):
        client = TestClient(app)

        def send(user, method, path, **kw):
            who["user"] = user
            return client.request(method, path, **kw)

        yield send


@pytest.mark.parametrize("method,path", [k for k, v in EXPECTED.items() if v != SIGNED_IN])
def test_without_the_permission_every_route_is_refused(call, repo, method, path):
    path = path.replace("{key:path}", "a.key").replace("{key}", "a").replace("{version}", "1")
    assert call(_user(), method, path).status_code == 403
    assert repo.mock_calls == []


@pytest.mark.parametrize("method,path", [k for k, v in EXPECTED.items() if v == C])
def test_a_reader_changes_nothing(call, repo, method, path):
    path = path.replace("{key:path}", "a.key").replace("{key}", "a")
    assert call(_user(R), method, path).status_code == 403
    assert repo.mock_calls == []


def test_a_reader_reads_and_a_contributor_writes(call):
    assert call(_user(R), "GET", "/config/v2/flags").status_code == 200
    assert call(_user(R), "GET", "/config/v2").status_code == 200
    assert call(_user(C), "POST", "/config/v2/flags/gists_enabled/toggle").status_code == 200


def test_anyone_signed_in_reads_one_flag(call, repo):
    repo.get_flag.return_value = _flag("arrow_export_enabled")
    assert call(_user(), "GET", "/config/v2/flags/arrow_export_enabled").json()["enabled"] is True
    assert call(None, "GET", "/config/v2/flags/arrow_export_enabled").status_code == 401


@pytest.mark.parametrize("key", sorted(config_v2.SECURITY_FLAGS))
def test_only_a_super_admin_changes_a_security_flag(call, repo, key):
    writes = [
        ("POST", "/config/v2/flags", {"json": {"flag_key": key, "enabled": False}}, 201),
        ("PUT", f"/config/v2/flags/{key}", {"json": {"enabled": False}}, 200),
        ("POST", f"/config/v2/flags/{key}/toggle", {}, 200),
        ("DELETE", f"/config/v2/flags/{key}", {}, 204),
    ]
    for method, path, kw, _ in writes:
        assert call(_user(C), method, path, **kw).status_code == 403
        assert call(_user(AccessLevel.ADMIN), method, path, **kw).status_code == 403
    assert repo.mock_calls == []
    for method, path, kw, ok in writes:
        assert call(_user(super_admin=True), method, path, **kw).status_code == ok


def test_the_environment_shows_no_password(call, monkeypatch):
    monkeypatch.setenv("CATALOG_PG_PASSWORD", "hunter2-hunter2")
    monkeypatch.setenv("CATALOG_DB_URI", "postgresql://u:hunter2-hunter2@db/x")
    monkeypatch.setenv("S3_SECRET_KEY", "hunter2-hunter2")
    monkeypatch.setenv("S3_REGION", "us-east-1")
    r = call(_user(R), "GET", "/config/env")
    assert r.status_code == 200
    assert "hunter2" not in r.text and "ter2" not in r.text
    assert r.json()["environment"]["S3_REGION"] == "us-east-1"


def _history(key):
    return ConfigHistoryItem(id=1, config_key=key, config_value="new-value", version=2, environment="production",
                             change_type="update", changed_by="api", changed_at=NOW, change_reason=None, previous_value="old-value")


def _audit(kind, key):
    return AuditLogItem(id=1, entity_type=kind, entity_key=key, action="update", old_value="old-value", new_value="new-value",
                        actor="api", actor_ip=None, performed_at=NOW, metadata=None)


def test_history_and_versions_hide_the_values_of_a_secret(repo):
    repo.get_history.side_effect = lambda k, *_: [_history(k)]
    repo.get_version.side_effect = lambda k, _v: _history(k)
    repo.secret_keys.side_effect = lambda keys: keys & {"s3.secret_key"}
    with patch.object(config_v2, "get_repository", return_value=repo):
        for shown in (
            config_v2.get_config_history("s3.secret_key", None, 50)[0],
            config_v2.get_config_version("s3.secret_key", 2),
        ):
            assert (shown.config_value, shown.previous_value) == (config_v2.MASK, config_v2.MASK)
        assert config_v2.get_config_history("s3.region", None, 50)[0].config_value == "new-value"


def test_the_audit_log_hides_the_values_of_a_secret(call, repo):
    # A flag that shares a secret item's name is a flag, not a secret.
    repo.get_audit_log.return_value = ([_audit("config", "s3.secret_key"), _audit("config", "s3.region"), _audit("feature_flag", "s3.secret_key")], 3)
    repo.secret_keys.side_effect = lambda keys: keys & {"s3.secret_key"}
    logs = call(_user(R), "GET", "/config/v2/audit").json()["logs"]
    assert [e["new_value"] for e in logs] == [config_v2.MASK, "new-value", "new-value"]
    assert [e["old_value"] for e in logs] == [config_v2.MASK, "old-value", "old-value"]


def test_a_key_counts_as_secret_unless_an_item_says_it_is_not():
    repo = ConfigRepository.__new__(ConfigRepository)
    cursor = MagicMock()
    cursor.__enter__.return_value = cursor
    cursor.fetchall.return_value = [{"config_key": "s3.region"}]
    with patch.object(ConfigRepository, "_get_cursor", return_value=cursor):
        assert repo.secret_keys({"s3.region", "deleted.key"}) == {"deleted.key"}
        assert repo.secret_keys(set()) == set()
    assert cursor.execute.call_count == 1

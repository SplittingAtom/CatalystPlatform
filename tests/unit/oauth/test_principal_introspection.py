"""Scope narrowing and the introspection contract for sign-in tokens (CAT-357): the pure parts."""

from uuid import uuid4

import pytest

from core import introspection
from core.introspection import CONTRACT_VERSION, TokenType, classify_credential, mcp_oauth_response
from core.oauth import tokens
from core.oauth.principal import narrow_to_scope
from models.auth import AccessLevel, CurrentUser, PermissionMatrix

MODULES = {"catalog": ("read", "write", "manage"), "query": ("read", "write"),
           "user_management": ("read", "write", "manage")}


def someone(levels, *, super_admin=False, service=False) -> CurrentUser:
    return CurrentUser(id=uuid4(), email="ada@example.test", display_name="Ada", is_super_admin=super_admin,
                       is_service_account=service, effective_permissions=PermissionMatrix(levels))


FULL = {"catalog": "admin", "query": "contributor", "workspaces": "reader", "shield": "none",
        "user_management": "admin"}


@pytest.mark.parametrize("scope,expected", [
    (("read", "write"), {"catalog": "admin", "query": "contributor", "workspaces": "reader"}),
    (("write",), {"catalog": "admin", "query": "contributor", "workspaces": "reader"}),
    (("read",), {"catalog": "reader", "query": "reader", "workspaces": "reader"}),
    ((), {}),
    (("admin",), {}),
    (("READ",), {}),
])
def test_narrowing(scope, expected):
    narrowed = narrow_to_scope(someone(FULL), scope)
    assert {m: l.value for m, l in narrowed.effective_permissions.root.items()} == expected


def test_narrowing_never_raises_a_level_and_never_keeps_super_admin_or_user_management():
    for scope in (("read",), ("write",), ("read", "write")):
        original = someone(FULL, super_admin=True, service=True)
        narrowed = narrow_to_scope(original, scope)
        assert narrowed.is_super_admin is False and narrowed.is_service_account is False
        assert "user_management" not in narrowed.effective_permissions.root
        for module, level in narrowed.effective_permissions.root.items():
            assert level <= original.effective_permissions.get(module) and level > AccessLevel.NONE
        # The shared, cached principal is untouched.
        assert original.is_super_admin is True and original.effective_permissions.root["user_management"] == "admin"
        assert narrowed.id == original.id and narrowed.email == original.email


def test_classification_by_prefix():
    assert classify_credential(tokens.generate(tokens.ACCESS)) is TokenType.MCP_OAUTH
    assert TokenType.MCP_OAUTH.value == "mcp_oauth"
    assert classify_credential(tokens.generate(tokens.INTERNAL)) is TokenType.MCP_INTERNAL
    assert TokenType.MCP_INTERNAL.value == "mcp_internal"
    for kind in (tokens.REFRESH, tokens.CODE):
        assert introspection.is_unintrospectable_oauth_value(tokens.generate(kind))
    assert not introspection.is_unintrospectable_oauth_value(tokens.generate(tokens.INTERNAL))
    assert introspection.is_unintrospectable_oauth_value("cmcp_client_abc")
    assert not introspection.is_unintrospectable_oauth_value(tokens.generate(tokens.ACCESS))
    for other in ("sk_live_x", "pk_live_x", "eyJhbGciOi.x.y"):
        assert not introspection.is_unintrospectable_oauth_value(other)
    # The three earlier types classify as before.
    assert classify_credential("sk_live_x") is TokenType.SERVICE_KEY
    assert classify_credential("pk_live_x") is TokenType.PERSONAL_KEY
    assert classify_credential("eyJhbGciOi.x.y") is TokenType.JWT


def test_contract_version_is_not_bumped():
    assert CONTRACT_VERSION == "1"


def test_response_shape_and_that_scope_follows_enforcement():
    person = narrow_to_scope(someone(FULL, super_admin=True), ("read",))
    body = mcp_oauth_response(person, MODULES, exp=1760400000, aud="https://mcp.example.test/mcp",
                              client_id="https://app.example.test/c.json", oauth_scope=("read",))
    assert body["ver"] == "1" and body["token_type"] == "mcp_oauth" and body["principal_type"] == "user"
    assert body["is_super_admin"] is False
    assert body["scope"] == "catalog:read query:read"        # no write, no manage, no user_management
    assert (body["aud"], body["client_id"], body["oauth_scope"], body["exp"]) == (
        "https://mcp.example.test/mcp", "https://app.example.test/c.json", "read", 1760400000)
    wide = mcp_oauth_response(narrow_to_scope(someone(FULL), ("write", "read")), MODULES, exp=1, aud="a",
                              client_id="c", oauth_scope=("write", "read"))
    assert wide["oauth_scope"] == "read write"
    assert wide["scope"] == "catalog:manage catalog:read catalog:write query:read query:write"


def test_even_a_principal_passed_in_unnarrowed_is_never_reported_as_super_admin():
    body = mcp_oauth_response(someone({}, super_admin=True), MODULES, exp=1, aud="a", client_id="c",
                              oauth_scope=("read",))
    assert body["is_super_admin"] is False

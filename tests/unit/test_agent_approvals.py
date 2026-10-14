"""Approval records + policy assembly (7c0c73f9)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from core.compute import agent_approvals as ap
from models.agents import ApprovalMode, Principal, RuleEffect, RuleScope, Scope, ToolRule

KEY = "k" * 40
NOW = datetime(2026, 10, 1, tzinfo=timezone.utc)


def _cfg(**env):
    return ap.ApprovalConfig.from_env({"AGENTS_APPROVAL_HMAC_KEY": KEY, **env})


def test_config_requires_key_and_sane_ttl():
    assert _cfg().ttl_seconds == 3600
    assert _cfg(AGENTS_APPROVAL_TTL_SECONDS="60").ttl_seconds == 60
    with pytest.raises(ap.ApprovalConfigError):
        ap.ApprovalConfig.from_env({})
    with pytest.raises(ap.ApprovalConfigError):
        _cfg(AGENTS_APPROVAL_TTL_SECONDS="5")
    with pytest.raises(ap.ApprovalConfigError):
        _cfg(AGENTS_APPROVAL_TTL_SECONDS="x")
    assert _cfg(AGENTS_APPROVAL_TTL_SECONDS="60").expires_at(NOW) == NOW + timedelta(seconds=60)


def test_hmac_is_canonical_keyed_and_tamper_evident():
    cfg = _cfg()
    h1 = ap.args_hmac(cfg, "bash", {"command": "ls", "cwd": "/x"})
    h2 = ap.args_hmac(cfg, "bash", {"cwd": "/x", "command": "ls"})
    assert h1 == h2 and len(h1) == 64
    assert ap.hash_matches(cfg, "bash", {"command": "ls", "cwd": "/x"}, h1.upper())
    assert not ap.hash_matches(cfg, "bash", {"command": "rm -rf /", "cwd": "/x"}, h1)
    assert not ap.hash_matches(cfg, "write", {"command": "ls", "cwd": "/x"}, h1)
    assert ap.args_hmac(_cfg(AGENTS_APPROVAL_HMAC_KEY="z" * 40), "bash", {"command": "ls", "cwd": "/x"}) != h1
    assert not ap.hash_matches(cfg, "bash", {}, "")


def test_strictest_mode():
    assert ap.strictest_mode(None, None) == ApprovalMode.ASK_ON_WRITE
    assert ap.strictest_mode("auto", ApprovalMode.ASK_ALL) == ApprovalMode.ASK_ALL
    assert ap.strictest_mode("ask-on-write", "auto") == ApprovalMode.ASK_ON_WRITE
    assert ap.strictest_mode("bypass", "auto") == ApprovalMode.AUTO


def _rule(scope, effect, glob, created, pattern=None):
    return ToolRule(id=uuid4(), scope=scope, scope_ref=None, workspace_ref="acme", user_id=None, service_account_id=None,
                    effect=effect, tool_glob=glob, arg_pattern=pattern, created_by=None, created_at=created)


def test_build_policy_orders_rules_platform_workspace_user():
    rules = [_rule(RuleScope.USER, RuleEffect.ALLOW, "read", NOW), _rule(RuleScope.PLATFORM, RuleEffect.DENY, "bash", NOW + timedelta(1)),
             _rule(RuleScope.WORKSPACE, RuleEffect.ASK, "write", NOW)]
    pol = ap.build_policy(ApprovalMode.AUTO, rules, headless=True, ttl_seconds=60)
    assert [r["scope"] for r in pol["rules"]] == ["platform", "workspace", "user"]
    assert pol["mode"] == "auto" and pol["headless"] is True and pol["ask_floor"] is True and pol["ttl_ms"] == 60000


def test_validate_remember_and_rule():
    assert ap.validate_remember({"scope": "user"}) == (RuleScope.USER, None)
    assert ap.validate_remember({"scope": "workspace", "arg_pattern": "ls"}) == (RuleScope.WORKSPACE, "ls")
    for bad in ("x", {"scope": "platform"}, {"arg_pattern": "("}, {"arg_pattern": "a" * 600}):
        with pytest.raises(ap.ApprovalError):
            ap.validate_remember(bad)

    class Repo:
        def create_rule(self, scope, *, rule_scope, effect, tool_glob, arg_pattern, created_by):
            return _rule(rule_scope, effect, tool_glob, NOW, arg_pattern)
    scope = Scope(workspace_ref="acme", principal=Principal(user_id=uuid4()))
    r = ap.remember_rule(Repo(), scope, tool="mcp__catalyst__query_sql", remember={"scope": "user"}, created_by=None)
    assert r.effect == RuleEffect.ALLOW and r.tool_glob == "mcp__catalyst__query_sql"
    with pytest.raises(ap.ApprovalError):
        ap.remember_rule(Repo(), scope, tool="bad tool!", remember={}, created_by=None)

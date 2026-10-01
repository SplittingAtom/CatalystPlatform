"""Approval records and policy assembly (spec fc2ee8af D9).

* :func:`canonical_args` / :func:`args_hmac`: the HMAC over the canonical JSON
  of a tool call's arguments, keyed by the Helm-provisioned
  ``AGENTS_APPROVAL_HMAC_KEY``. The client echoes the hash it was shown; a
  mismatch on resume means tampering and the decision is rejected.
* :class:`ApprovalConfig`: TTL (``AGENTS_APPROVAL_TTL_SECONDS``, default 1 h).
* :func:`strictest_mode`: when a definition and the user's settings disagree,
  the stricter approval mode wins (there is no bypass mode).
* :func:`build_policy`: the per-session policy the pod enforces — mode, the
  tool rules in evaluation order, the lake-write ask floor, headless flag.
* :func:`remember_rule`: an "approve and remember" decision as a tool_rules row.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from models.agents import ApprovalMode, RuleEffect, RuleScope, Scope, ToolRule

DEFAULT_TTL_SECONDS = 3600
MIN_TTL_SECONDS = 30
STRICTNESS = {ApprovalMode.AUTO: 0, ApprovalMode.ASK_ON_WRITE: 1, ApprovalMode.ASK_ALL: 2}
TOOL_GLOB_RE = re.compile(r"^[A-Za-z0-9_*?.:-]{1,256}$")
MAX_ARG_PATTERN = 512


class ApprovalError(ValueError):
    pass


class ApprovalConfigError(RuntimeError):
    pass


@dataclass(frozen=True)
class ApprovalConfig:
    hmac_key: bytes
    ttl_seconds: int

    @classmethod
    def from_env(cls, env: Optional[dict[str, str]] = None) -> "ApprovalConfig":
        e = os.environ if env is None else env
        key = (e.get("AGENTS_APPROVAL_HMAC_KEY") or "").strip()
        if len(key) < 32:
            raise ApprovalConfigError("AGENTS_APPROVAL_HMAC_KEY must be set (>= 32 characters) for approval integrity")
        try:
            ttl = int(e.get("AGENTS_APPROVAL_TTL_SECONDS") or DEFAULT_TTL_SECONDS)
        except ValueError as err:
            raise ApprovalConfigError(f"AGENTS_APPROVAL_TTL_SECONDS must be an integer: {err}") from err
        if ttl < MIN_TTL_SECONDS:
            raise ApprovalConfigError(f"AGENTS_APPROVAL_TTL_SECONDS must be >= {MIN_TTL_SECONDS}")
        return cls(hmac_key=key.encode("utf-8"), ttl_seconds=ttl)

    def expires_at(self, now: Optional[datetime] = None) -> datetime:
        return (now or datetime.now(timezone.utc)) + timedelta(seconds=self.ttl_seconds)


def canonical_args(args: Any) -> str:
    return json.dumps(args if args is not None else {}, sort_keys=True, separators=(",", ":"), default=str)


def args_hmac(config: ApprovalConfig, tool: str, args: Any) -> str:
    msg = f"{tool}\n{canonical_args(args)}".encode("utf-8")
    return hmac.new(config.hmac_key, msg, hashlib.sha256).hexdigest()


def hash_matches(config: ApprovalConfig, tool: str, args: Any, presented: str) -> bool:
    expected = args_hmac(config, tool, args)
    return hmac.compare_digest(expected, (presented or "").strip().lower())


def strictest_mode(*modes: Optional[ApprovalMode | str]) -> ApprovalMode:
    """The strictest of the given modes (unknown/None ignored; default ask-on-write)."""
    best: Optional[ApprovalMode] = None
    for m in modes:
        if m is None:
            continue
        try:
            mode = m if isinstance(m, ApprovalMode) else ApprovalMode(str(m))
        except ValueError:
            continue
        if best is None or STRICTNESS[mode] > STRICTNESS[best]:
            best = mode
    return best or ApprovalMode.ASK_ON_WRITE


def rule_view(rule: ToolRule) -> dict[str, Any]:
    return {"scope": rule.scope.value, "effect": rule.effect.value, "tool_glob": rule.tool_glob, "arg_pattern": rule.arg_pattern}


def build_policy(mode: ApprovalMode, rules: list[ToolRule], *, headless: bool, ttl_seconds: int) -> dict[str, Any]:
    """The policy document the pod's approval extension evaluates (D9 order)."""
    order = {RuleScope.PLATFORM: 0, RuleScope.WORKSPACE: 1, RuleScope.USER: 2}
    ordered = sorted(rules, key=lambda r: (order[r.scope], r.created_at))
    return {"v": 1, "mode": mode.value, "headless": headless, "ask_floor": True, "ttl_ms": ttl_seconds * 1000,
            "rules": [rule_view(r) for r in ordered]}


def validate_remember(remember: Any) -> tuple[RuleScope, Optional[str]]:
    """``remember: {scope: user|workspace, arg_pattern?}`` → (scope, pattern)."""
    if not isinstance(remember, dict):
        raise ApprovalError("remember must be an object {scope, arg_pattern?}")
    scope_raw = str(remember.get("scope") or "user")
    if scope_raw not in (RuleScope.USER.value, RuleScope.WORKSPACE.value):
        raise ApprovalError("remember.scope must be 'user' or 'workspace'")
    pattern = remember.get("arg_pattern")
    if pattern is not None:
        pattern = str(pattern)
        if len(pattern) > MAX_ARG_PATTERN:
            raise ApprovalError(f"remember.arg_pattern exceeds {MAX_ARG_PATTERN} characters")
        try:
            re.compile(pattern)
        except re.error as e:
            raise ApprovalError(f"remember.arg_pattern is not a valid regex: {e}") from e
    return RuleScope(scope_raw), pattern


def remember_rule(repo: Any, scope: Scope, *, tool: str, remember: Any, created_by) -> ToolRule:
    """Persist an approve-and-remember decision as an allow rule for the tool."""
    rule_scope, pattern = validate_remember(remember)
    if not TOOL_GLOB_RE.match(tool):
        raise ApprovalError(f"tool name {tool!r} cannot be turned into a rule")
    return repo.create_rule(scope, rule_scope=rule_scope, effect=RuleEffect.ALLOW, tool_glob=tool,
                            arg_pattern=pattern, created_by=created_by)

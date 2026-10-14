"""Agent settings resolver (spec fc2ee8af D8).

Precedence, finest wins per field:
``user-workspace > user-global > workspace defaults > platform defaults``.
Platform defaults come from Helm-provisioned env (``AGENTS_DEFAULT_*``). The
resolver is pure: it takes the four levels and returns every field with its
value and the level that supplied it (provenance), so ``/effective`` and the
wake-time materializer share one truth.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Mapping, Optional

from models.agents import AgentSettings, ApprovalMode

FIELDS = ("default_agent_id", "default_model", "approval_mode", "enabled_skills", "disabled_skills", "enabled_connections", "ui_prefs")
LEVELS = ("platform", "workspace", "user_global", "user_workspace")


class SettingsError(ValueError):
    pass


@dataclass(frozen=True)
class PlatformDefaults:
    default_model: str
    approval_mode: ApprovalMode
    default_agent_id: Optional[str] = None

    @classmethod
    def from_env(cls, env: Optional[Mapping[str, str]] = None) -> "PlatformDefaults":
        e = os.environ if env is None else env
        mode = (e.get("AGENTS_DEFAULT_APPROVAL_MODE") or ApprovalMode.ASK_ON_WRITE.value).strip()
        try:
            approval = ApprovalMode(mode)
        except ValueError as err:
            raise SettingsError(f"AGENTS_DEFAULT_APPROVAL_MODE must be one of {[m.value for m in ApprovalMode]}, got {mode!r}") from err
        return cls(default_model=(e.get("AGENTS_DEFAULT_MODEL") or "catalyst/code").strip(),
                   approval_mode=approval, default_agent_id=(e.get("AGENTS_DEFAULT_AGENT_ID") or "").strip() or None)

    def as_settings(self) -> AgentSettings:
        return AgentSettings(default_model=self.default_model, approval_mode=self.approval_mode,
                             enabled_skills=[], disabled_skills=[], enabled_connections=[], ui_prefs={})


@dataclass(frozen=True)
class EffectiveField:
    value: Any
    source: str  # one of LEVELS


def resolve_effective(platform: AgentSettings, workspace: Optional[AgentSettings],
                      user_global: Optional[AgentSettings], user_workspace: Optional[AgentSettings]) -> dict[str, EffectiveField]:
    """Per field, the finest level that sets it (None = unset at that level)."""
    layers = (("user_workspace", user_workspace), ("user_global", user_global), ("workspace", workspace), ("platform", platform))
    out: dict[str, EffectiveField] = {}
    for field in FIELDS:
        for level, settings in layers:
            if settings is None:
                continue
            value = getattr(settings, field)
            if value is not None:
                out[field] = EffectiveField(value=value, source=level)
                break
        else:
            out[field] = EffectiveField(value=None, source="platform")
    return out


def effective_as_settings(effective: dict[str, EffectiveField]) -> AgentSettings:
    return AgentSettings(**{field: effective[field].value for field in FIELDS})


def effective_view(effective: dict[str, EffectiveField]) -> dict[str, dict[str, Any]]:
    def jsonable(v: Any) -> Any:
        if isinstance(v, ApprovalMode):
            return v.value
        if isinstance(v, list):
            return [str(x) for x in v]
        return str(v) if hasattr(v, "hex") else v  # UUIDs
    return {field: {"value": jsonable(f.value), "source": f.source} for field, f in effective.items()}

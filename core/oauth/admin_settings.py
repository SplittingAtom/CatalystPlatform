"""Reading and writing the MCP sign-in switches and lifetimes (CAT-360).

Five values, and only these five: the switch for the MCP servers, the switch for
web applications (CAT-369), the switch for dynamic client registration, and the
two lifetimes (D3, D6). They live
where the rest of the configuration lives, in ``public.feature_flags`` and
``public.app_config``, so a change is recorded in the configuration audit log
with who made it. Nothing here can touch another flag.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from core.oauth.settings import (
    DEFAULT_MAX_DAYS, DEFAULT_REFRESH_DAYS, FLAG_DYNAMIC_REGISTRATION, FLAG_ENABLED, FLAG_WEB_ENABLED,
    KEY_MAX_DAYS, KEY_REFRESH_DAYS, MAX_DAYS_LIMIT, clamp_days, clear_settings_cache,
)

ENVIRONMENT = "production"
_FLAG_NOTES = {
    FLAG_ENABLED: "Sign-in (OAuth 2.1) for the MCP servers. Off: authorization and tokens refuse; "
                  "API keys keep working.",
    FLAG_WEB_ENABLED: "Sign-in (OAuth 2.1) for web applications that use Catalyst for sign-in, such as "
                      "Hadron. Off: nobody can sign in to them and their sessions are refused.",
    FLAG_DYNAMIC_REGISTRATION: "Dynamic client registration (RFC 7591) for MCP sign-in.",
}
_KEY_NOTES = {
    KEY_REFRESH_DAYS: "MCP sign-in: days a connection stays alive without being used.",
    KEY_MAX_DAYS: "MCP sign-in: days after which a connection must be approved again.",
}


class InvalidSettings(ValueError):
    """code: invalid_lifetimes"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


@dataclass(frozen=True)
class StoredSettings:
    """The stored values as they are, not combined with whether authentication is on."""

    enabled: bool
    web_enabled: bool
    dynamic_registration: bool
    refresh_days: int
    max_days: int

    def view(self) -> dict[str, Any]:
        return {"enabled": self.enabled, "web_enabled": self.web_enabled,
                "dynamic_registration": self.dynamic_registration,
                "refresh_days": self.refresh_days, "max_days": self.max_days,
                "limits": {"min_days": 1, "max_days": MAX_DAYS_LIMIT}}


class SettingsStore:
    def __init__(self, repository: Any) -> None:
        self._repo = repository   # core.config_repository.ConfigRepository

    def read(self) -> StoredSettings:
        refresh_item = self._repo.get(KEY_REFRESH_DAYS, ENVIRONMENT)
        max_item = self._repo.get(KEY_MAX_DAYS, ENVIRONMENT)
        refresh, maximum = clamp_days(refresh_item.config_value if refresh_item else DEFAULT_REFRESH_DAYS,
                                      max_item.config_value if max_item else DEFAULT_MAX_DAYS)
        return StoredSettings(enabled=bool(self._repo.is_flag_enabled(FLAG_ENABLED)),
                              web_enabled=bool(self._repo.is_flag_enabled(FLAG_WEB_ENABLED)),
                              dynamic_registration=bool(self._repo.is_flag_enabled(FLAG_DYNAMIC_REGISTRATION)),
                              refresh_days=refresh, max_days=maximum)

    def write(self, *, actor: str, actor_ip: Optional[str] = None, enabled: Optional[bool] = None,
              web_enabled: Optional[bool] = None, dynamic_registration: Optional[bool] = None,
              refresh_days: Optional[int] = None, max_days: Optional[int] = None) -> StoredSettings:
        """Change the values given; leave the others. Lifetimes are checked
        together, against the values that will be in force afterwards."""
        current = self.read()
        refresh = current.refresh_days if refresh_days is None else refresh_days
        maximum = current.max_days if max_days is None else max_days
        for value in (refresh, maximum):
            if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_DAYS_LIMIT:
                raise InvalidSettings("invalid_lifetimes", f"Lifetimes are whole days from 1 to {MAX_DAYS_LIMIT}.")
        if refresh > maximum:
            raise InvalidSettings("invalid_lifetimes", "The idle limit cannot be longer than the overall limit.")
        try:
            if enabled is not None and enabled != current.enabled:
                self._set_flag(FLAG_ENABLED, enabled, actor, actor_ip)
            if web_enabled is not None and web_enabled != current.web_enabled:
                self._set_flag(FLAG_WEB_ENABLED, web_enabled, actor, actor_ip)
            if dynamic_registration is not None and dynamic_registration != current.dynamic_registration:
                self._set_flag(FLAG_DYNAMIC_REGISTRATION, dynamic_registration, actor, actor_ip)
            if maximum != current.max_days:
                self._set_value(KEY_MAX_DAYS, maximum, actor, actor_ip)
            if refresh != current.refresh_days:
                self._set_value(KEY_REFRESH_DAYS, refresh, actor, actor_ip)
        finally:
            clear_settings_cache()   # this process at once; others within the cache's few seconds
        return self.read()

    def _set_flag(self, key: str, enabled: bool, actor: str, actor_ip: Optional[str]) -> None:
        from models.config import FeatureFlagCreate, FeatureFlagUpdate

        if self._repo.update_flag(key, FeatureFlagUpdate(enabled=enabled), actor=actor, actor_ip=actor_ip) is None:
            self._repo.create_flag(FeatureFlagCreate(flag_key=key, enabled=enabled, description=_FLAG_NOTES[key]),
                                   actor=actor, actor_ip=actor_ip)

    def _set_value(self, key: str, value: int, actor: str, actor_ip: Optional[str]) -> None:
        from models.config import ConfigCreate, ConfigUpdate

        update = ConfigUpdate(config_value=value, change_reason="MCP sign-in settings")
        if self._repo.update(key, update, environment=ENVIRONMENT, actor=actor, actor_ip=actor_ip) is None:
            self._repo.create(ConfigCreate(config_key=key, config_value=value, environment=ENVIRONMENT,
                                           description=_KEY_NOTES[key]), actor=actor, actor_ip=actor_ip)

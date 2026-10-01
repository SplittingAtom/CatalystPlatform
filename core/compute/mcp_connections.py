"""Pure helpers behind the MCP connection routes and the wake-time injector (D7).

* credential sealing — AES-256-GCM envelope (same wrapping key as env-var
  secrets); plaintext exists only inside one request or one wake;
* credential headers — the one header a probe or a pod sends per auth kind;
* consent payloads — what the consent screen shows: every live tool with its
  annotation-derived risk, the default (readOnlyHint-only) selection, and what
  changed since the user last consented;
* pod exposure — the ``mcp.json`` entry for a connection: ``hidden`` server
  exposure with per-tool ``direct`` overrides for consented, unchanged tools, and
  a header that references the token's env variable (never the token itself).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Optional

from core.compute import env_crypto
from core.compute import mcp_client as mc

TOKEN_ENV_PREFIX = "CATALYST_MCP_TOKEN_"
TOKEN_ENV_ID_CHARS = 8
API_KEY_HEADERS = ("Authorization", "X-API-Key")
REFRESH_SKEW = timedelta(minutes=2)
# At wake the token lives in the pod env until the next restart: refresh anything that would
# expire within the pod's idle horizon (hibernate after 30 min idle; generous margin).
WAKE_REFRESH_HORIZON = timedelta(hours=2)


class CredentialError(ValueError):
    pass


def seal(plaintext: str, key: bytes) -> str:
    return env_crypto.encrypt(plaintext, key)


def open_sealed(token: Optional[str], key: bytes) -> Optional[str]:
    if not token:
        return None
    try:
        return env_crypto.decrypt(token, key)
    except env_crypto.DecryptionError as e:
        raise CredentialError("stored credential cannot be decrypted (wrapping key rotated?)") from e


def token_env_name(connection_id: Any) -> str:
    """``CATALYST_MCP_TOKEN_<first 8 hex of the connection id>`` (CATALYST_ is reserved + allow-listed)."""
    return TOKEN_ENV_PREFIX + str(connection_id).replace("-", "")[:TOKEN_ENV_ID_CHARS].upper()


def credential_headers(auth_kind: str, secret: Optional[str], *, header: str = "Authorization") -> dict[str, str]:
    """Headers for one probe. api_key: the chosen header; oauth: a bearer; none: nothing."""
    if auth_kind == "none" or not secret:
        return {}
    if auth_kind == "api_key" and header == "X-API-Key":
        return {"X-API-Key": secret}
    return {"Authorization": f"Bearer {secret}"}


def expires_at_from(expires_in: Optional[int], *, now: Optional[datetime] = None) -> Optional[datetime]:
    if expires_in is None:
        return None
    return (now or datetime.now(timezone.utc)) + timedelta(seconds=int(expires_in))


def needs_refresh(expires_at: Optional[datetime], *, now: Optional[datetime] = None, horizon: timedelta = REFRESH_SKEW) -> bool:
    if expires_at is None:
        return False
    return (now or datetime.now(timezone.utc)) + horizon >= expires_at


@dataclass(frozen=True)
class ConsentView:
    tools_hash: str
    tools: list[dict[str, Any]]
    default_exposed: list[str]
    changed: list[str]
    added: list[str]
    removed: list[str]

    def as_dict(self) -> dict[str, Any]:
        return {"tools_hash": self.tools_hash, "tools": self.tools, "default_exposed": self.default_exposed,
                "changed": self.changed, "added": self.added, "removed": self.removed}


def consent_view(live_snapshot: Any, *, consented_snapshot: Any = None, exposed: Optional[list[str]] = None) -> ConsentView:
    """The consent screen: every live tool with risk + whether it is currently exposed; diff since consent."""
    snap = mc.canonical_snapshot(live_snapshot or [])
    d = mc.diff(consented_snapshot, snap) if consented_snapshot else mc.ToolDiff(added=[t["name"] for t in snap])
    exposure = mc.exposure_for(exposed=exposed or [], consented=consented_snapshot, live=snap)
    tools = [{"name": t["name"], "description": t["description"], "risk": mc.risk_of(t.get("annotations")),
              "annotations": t.get("annotations"), "exposed": exposure.get(t["name"]) == "direct",
              "changed": t["name"] in d.changed, "added": t["name"] in d.added} for t in snap]
    return ConsentView(tools_hash=mc.tools_hash(snap), tools=tools, default_exposed=mc.default_exposed(snap),
                       changed=list(d.changed), added=list(d.added), removed=list(d.removed))


def pod_server_entry(*, name: str, url: str, auth_kind: str, env_name: Optional[str], api_key_header: str,
                     exposed: list[str], consented_snapshot: Any, live_snapshot: Any, description: str = "") -> dict[str, Any]:
    """One ``mcpServers`` entry for Pi: hidden by default, consented unchanged tools ``direct``,
    credential as a ``${ENV}`` reference. Never contains a secret."""
    exposure = mc.exposure_for(exposed=exposed, consented=consented_snapshot, live=live_snapshot)
    direct = {n: "direct" for n, e in sorted(exposure.items()) if e == "direct"}
    entry: dict[str, Any] = {"url": url, "exposure": "hidden", "toolExposure": direct, "enabled": bool(direct)}
    if description:
        entry["description"] = description
    if auth_kind in ("api_key", "oauth") and env_name:
        header = "X-API-Key" if (auth_kind == "api_key" and api_key_header == "X-API-Key") else "Authorization"
        value = "${%s}" % env_name if header == "X-API-Key" else "Bearer ${%s}" % env_name
        entry["headers"] = {header: value}
    return entry


def validate_api_key_header(header: str) -> str:
    if header not in API_KEY_HEADERS:
        raise CredentialError(f"api key header must be one of {', '.join(API_KEY_HEADERS)}")
    return header


def exposed_subset(requested: Optional[list[str]], snapshot: Any) -> list[str]:
    """Requested names ∩ live tool names (default: readOnlyHint tools)."""
    names = {t["name"] for t in mc.canonical_snapshot(snapshot or [])}
    if requested is None:
        return mc.default_exposed(snapshot or [])
    return sorted({str(n) for n in requested} & names)


def summarize(reg: Mapping[str, Any] | Any, conn: Any) -> dict[str, Any]:
    """A registration row + the caller's connection (or None) for the list views."""
    r = reg if isinstance(reg, Mapping) else reg.model_dump(mode="json")
    c = None if conn is None else (conn if isinstance(conn, Mapping) else conn.model_dump(mode="json"))
    return {**{k: v for k, v in r.items() if k != "tools_snapshot"}, "tool_count": len(r.get("tools_snapshot") or []),
            "connection": None if c is None else {k: v for k, v in c.items() if k != "consented_snapshot"}}

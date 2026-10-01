"""Wake-time MCP credentials for an agent pod (spec fc2ee8af D7).

The provisioner calls :func:`wake_bundle` while (re)creating a pod: for every
connection the owner enabled it opens the sealed credential (refreshing an
expiring OAuth access token through the control-plane client first) and returns

* ``env`` — ``CATALYST_MCP_TOKEN_<id8> → plaintext`` for the per-instance
  k8s Secret the pod mounts via ``envFrom`` (never written to the PV), and
* ``servers`` — the secret-free ``mcpServers`` entries the materializer ships
  to the pod's ``mcp.json`` (header values are ``${ENV}`` references).

A connection whose credential cannot be opened or refreshed is skipped with a
warning (names only); it never blocks the wake.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Optional
from uuid import UUID

from core.compute import mcp_connections as cx
from core.compute import mcp_oauth as oa
from models.agents import McpConnectionSecrets, McpRegistration, Principal, Scope

logger = logging.getLogger(__name__)
ACTIVE_STATUSES = frozenset({"connected", "needs_reconsent"})


@dataclass(frozen=True)
class WakeBundle:
    env: dict[str, str] = field(default_factory=dict)
    servers: dict[str, dict[str, Any]] = field(default_factory=dict)
    skipped: list[str] = field(default_factory=list)


async def resolve_token(repo, scope: Scope, reg: McpRegistration, row: McpConnectionSecrets, key: bytes, *,
                        http_factory: Callable[[], Any]) -> tuple[Optional[str], str]:
    """(plaintext credential, header name) for one connection; refreshes an expiring OAuth token."""
    if reg.auth_kind == "api_key":
        header = row.issuer if row.issuer in cx.API_KEY_HEADERS else "Authorization"
        return cx.open_sealed(row.api_key_enc, key), header
    if reg.auth_kind != "oauth":
        return None, "Authorization"
    token = cx.open_sealed(row.access_token_enc, key)
    if not (cx.needs_refresh(row.expires_at) and row.refresh_token_enc):
        return token, "Authorization"
    client_row = repo.get_oauth_client(reg.id, row.issuer or "")
    meta = (client_row.metadata if client_row and isinstance(client_row.metadata, dict) else {}) or {}
    if client_row is None or not meta.get("token_endpoint"):
        raise cx.CredentialError("OAuth client for this server is missing; reconnect")
    async with http_factory() as http:
        try:
            tok = await oa.refresh_token(token_endpoint=str(meta["token_endpoint"]), http=http,
                                         refresh_token=cx.open_sealed(row.refresh_token_enc, key) or "", resource=meta.get("resource"),
                                         client_id=client_row.client_id, client_secret=cx.open_sealed(client_row.client_secret_enc, key),
                                         auth_method=client_row.auth_method, scope=" ".join(row.scopes) or None)
        except oa.OAuthError as e:
            raise cx.CredentialError(f"token refresh failed: {e}") from e
    repo.update_connection(scope, row.id, access_token_enc=cx.seal(tok.access_token, key),
                           refresh_token_enc=cx.seal(tok.refresh_token, key) if tok.refresh_token else row.refresh_token_enc,
                           expires_at=cx.expires_at_from(tok.expires_in), scopes=(tok.scope or "").split() or list(row.scopes))
    return tok.access_token, "Authorization"


async def wake_bundle(repo, *, user_id: UUID, workspace_ref: str, connection_ids: Iterable[UUID], key: bytes,
                      http_factory: Callable[[], Any], refresh: bool = True) -> WakeBundle:
    """``refresh=False`` builds the server entries only (no credential is opened or refreshed)."""
    scope = Scope(workspace_ref=workspace_ref, principal=Principal(user_id=user_id))
    ids = list(connection_ids)
    if not ids:
        return WakeBundle()
    rows = repo.list_connection_secrets(scope, ids)
    regs = {r.id: r for r in repo.list_registrations(scope)}
    env: dict[str, str] = {}
    servers: dict[str, dict[str, Any]] = {}
    skipped: list[str] = []
    for row in rows:
        reg = regs.get(row.registration_id)
        if reg is None or row.status not in ACTIVE_STATUSES:
            continue
        env_name = cx.token_env_name(row.id)
        header = "Authorization"
        if not refresh:
            header = row.issuer if (reg.auth_kind == "api_key" and row.issuer in cx.API_KEY_HEADERS) else "Authorization"
            has_cred = bool(row.api_key_enc or row.access_token_enc)
            servers[reg.name] = cx.pod_server_entry(name=reg.name, url=reg.url, auth_kind=reg.auth_kind, env_name=env_name if has_cred else None,
                                                    api_key_header=header, exposed=list(row.exposed_tools), consented_snapshot=row.consented_snapshot,
                                                    live_snapshot=reg.tools_snapshot)
            continue
        try:
            token, header = await resolve_token(repo, scope, reg, row, key, http_factory=http_factory)
        except cx.CredentialError as e:
            logger.warning("mcp connection %s (%s) skipped at wake: %s", row.id, reg.name, e)
            skipped.append(reg.name)
            continue
        if token:
            env[env_name] = token
        servers[reg.name] = cx.pod_server_entry(name=reg.name, url=reg.url, auth_kind=reg.auth_kind, env_name=env_name if token else None,
                                                api_key_header=header, exposed=list(row.exposed_tools), consented_snapshot=row.consented_snapshot,
                                                live_snapshot=reg.tools_snapshot)
    return WakeBundle(env=env, servers=servers, skipped=skipped)

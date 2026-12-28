"""Grants (consent) and authorization codes."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any, Optional, Sequence

from core.oauth import tokens
from core.oauth.models import CodeResult, Grant, GrantView, RedeemedCode
from core.oauth.repository_base import _Base
from models.auth import AuditEventType

_GRANT_COLUMNS = (
    "id, user_id, oauth_client_id, resource, scope, consented_at, expires_at, last_used_at, "
    "revoked_at, revoked_reason"
)
_G_COLUMNS = ", ".join(f"g.{c}" for c in _GRANT_COLUMNS.split(", "))

# A grant is live while it is not revoked or past its hard limit, its client is
# not blocked and its person is active. Aliases: g grants, c clients, u users.
# One parameter: now.
LIVE_GRANT = "g.revoked_at IS NULL AND g.expires_at > %s AND NOT c.blocked AND u.is_active IS TRUE"
GRANT_JOINS = (
    "JOIN public.oauth_clients c ON c.id = g.oauth_client_id "
    "JOIN public.users u ON u.id = g.user_id"
)


def revoke_user_grants_in_tx(cursor: Any, user_id: str, *, reason: str, now: datetime,
                             actor_id: Optional[str] = None) -> int:
    """End every grant of a person on the CALLER's transaction (deactivation,
    password change), so the two commit or fail together. Raises on error."""
    cursor.execute(
        "UPDATE public.oauth_grants SET revoked_at = %s, revoked_reason = %s, revoked_by = %s "
        "WHERE user_id = %s AND revoked_at IS NULL",
        (now, reason, str(actor_id) if actor_id else None, str(user_id)))
    count = max(cursor.rowcount, 0)
    if count:
        _Base._audit(cursor, AuditEventType.OAUTH_ACCESS_REVOKED, user_id=str(actor_id) if actor_id else None,
                     details={"target": "user_grants", "reason": reason, "count": count,
                              "target_user_id": str(user_id)})
    return count


class GrantQueries(_Base):
    # -- grants ------------------------------------------------------------
    def get_grant(self, grant_id: str) -> Optional[Grant]:
        with self._cursor() as cursor:
            cursor.execute(f"SELECT {_GRANT_COLUMNS} FROM public.oauth_grants WHERE id = %s", (grant_id,))
            row = cursor.fetchone()
        return Grant.from_row(row) if row else None

    def get_live_grant(self, user_id: str, oauth_client_id: str, resource: str) -> Optional[Grant]:
        """The remembered consent for this person, client and resource, if still live."""
        with self._cursor() as cursor:
            cursor.execute(
                f"SELECT {_G_COLUMNS} FROM public.oauth_grants g {GRANT_JOINS} "
                f"WHERE g.user_id = %s AND g.oauth_client_id = %s AND g.resource = %s AND {LIVE_GRANT}",
                (user_id, oauth_client_id, resource, self._now()))
            row = cursor.fetchone()
        return Grant.from_row(row) if row else None

    def record_consent(self, *, user_id: str, oauth_client_id: str, resource: str, scope: Sequence[str],
                       lifetime_seconds: int, ip_address: Optional[str] = None,
                       user_agent: Optional[str] = None) -> Grant:
        """The person approved: create the grant, or widen the live one.

        Approving again restarts the hard limit, because the person was present
        and chose to. Call this only for an explicit approval.
        """
        now = self._now()
        with self._cursor() as cursor:
            # A row past its hard limit still holds the one-live-row slot: retire it.
            cursor.execute(
                "UPDATE public.oauth_grants SET revoked_at = %s, revoked_reason = 'expired' "
                "WHERE user_id = %s AND oauth_client_id = %s AND resource = %s "
                "AND revoked_at IS NULL AND expires_at <= %s",
                (now, user_id, oauth_client_id, resource, now))
            cursor.execute(
                f"""
                INSERT INTO public.oauth_grants
                    (user_id, oauth_client_id, resource, scope, created_at, consented_at, expires_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (user_id, oauth_client_id, resource) WHERE revoked_at IS NULL DO UPDATE SET
                    scope = ARRAY(SELECT DISTINCT unnest(public.oauth_grants.scope || EXCLUDED.scope) ORDER BY 1),
                    consented_at = EXCLUDED.consented_at, expires_at = EXCLUDED.expires_at
                RETURNING {_GRANT_COLUMNS}, (xmax = 0) AS created
                """,
                (user_id, oauth_client_id, resource, sorted(set(scope)), now, now,
                 now + timedelta(seconds=lifetime_seconds)))
            row = cursor.fetchone()
            self._audit(cursor, AuditEventType.OAUTH_CONSENT_GRANTED, user_id=user_id,
                        details={"grant_id": str(row["id"]), "oauth_client_id": str(oauth_client_id),
                                 "resource": resource, "scope": sorted(row["scope"]),
                                 "new": bool(row["created"])},
                        ip_address=ip_address, user_agent=user_agent)
        return Grant.from_row(row)

    def list_grants(self, *, user_id: Optional[str] = None, live_only: bool = True) -> list[GrantView]:
        """Connected applications: one person's, or everyone's (administrator)."""
        where, params = ["TRUE"], []
        if user_id is not None:
            where.append("g.user_id = %s")
            params.append(user_id)
        if live_only:
            where.append("g.revoked_at IS NULL AND g.expires_at > %s")
            params.append(self._now())
        with self._cursor() as cursor:
            cursor.execute(
                f"SELECT {_G_COLUMNS}, c.client_id, c.client_name, c.kind AS client_kind, "
                f"c.blocked AS client_blocked, u.email AS user_email "
                f"FROM public.oauth_grants g {GRANT_JOINS} "
                f"WHERE {' AND '.join(where)} ORDER BY g.consented_at DESC, g.id",
                tuple(params))
            return [GrantView(grant=Grant.from_row(r), client_id=r["client_id"], client_name=r["client_name"],
                              client_kind=r["client_kind"], client_blocked=bool(r["client_blocked"]),
                              user_email=r["user_email"]) for r in cursor.fetchall()]

    def touch_grant(self, grant_id: str, *, min_interval_seconds: int = 300) -> None:
        """Record use, at most once per interval (this runs on the introspection path)."""
        now = self._now()
        with self._cursor() as cursor:
            cursor.execute(
                "UPDATE public.oauth_grants SET last_used_at = %s "
                "WHERE id = %s AND (last_used_at IS NULL OR last_used_at < %s)",
                (now, grant_id, now - timedelta(seconds=min_interval_seconds)))

    def revoke_grant(self, grant_id: str, *, reason: str, actor_id: Optional[str] = None,
                     owner_id: Optional[str] = None) -> Optional[Grant]:
        """End a grant. With ``owner_id`` only that person's own grant matches.
        None when there was nothing live to end."""
        owner = "AND user_id = %s" if owner_id is not None else ""
        params: list[Any] = [self._now(), reason, actor_id, grant_id]
        if owner_id is not None:
            params.append(owner_id)
        with self._cursor() as cursor:
            cursor.execute(
                f"UPDATE public.oauth_grants SET revoked_at = %s, revoked_reason = %s, revoked_by = %s "
                f"WHERE id = %s AND revoked_at IS NULL {owner} RETURNING {_GRANT_COLUMNS}",
                tuple(params))
            row = cursor.fetchone()
            if row is None:
                return None
            self._audit(cursor, AuditEventType.OAUTH_ACCESS_REVOKED, user_id=actor_id,
                        details={"target": "grant", "reason": reason, "grant_id": str(row["id"]),
                                 "oauth_client_id": str(row["oauth_client_id"]),
                                 "target_user_id": str(row["user_id"])})
        return Grant.from_row(row)

    def revoke_user_grants(self, user_id: str, *, reason: str, actor_id: Optional[str] = None) -> int:
        with self._cursor() as cursor:
            return revoke_user_grants_in_tx(cursor, user_id, reason=reason, now=self._now(), actor_id=actor_id)

    def revoke_sso_only_grants(self, *, reason: str) -> int:
        """End the grants of every person who can only sign in through SSO
        (``users.is_idp_managed``). Used by the SSO kill switch."""
        with self._cursor() as cursor:
            cursor.execute(
                "UPDATE public.oauth_grants g SET revoked_at = %s, revoked_reason = %s "
                "FROM public.users u WHERE u.id = g.user_id AND u.is_idp_managed = TRUE "
                "AND g.revoked_at IS NULL",
                (self._now(), reason))
            count = max(cursor.rowcount, 0)
            if count:
                self._audit(cursor, AuditEventType.OAUTH_ACCESS_REVOKED,
                            details={"target": "sso_only_grants", "reason": reason, "count": count})
        return count

    # -- authorization codes -----------------------------------------------
    def create_authorization_code(self, *, grant_id: str, redirect_uri: str, scope: Sequence[str],
                                  code_challenge: str, ttl_seconds: int = 60) -> str:
        """Returns the plain code. Only its hash is stored."""
        code = tokens.generate(tokens.CODE)
        now = self._now()
        with self._cursor() as cursor:
            cursor.execute(
                "INSERT INTO public.oauth_authorization_codes "
                "(code_hash, grant_id, family_id, redirect_uri, scope, code_challenge, created_at, expires_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                (tokens.hash_value(code), grant_id, str(uuid.uuid4()), redirect_uri, sorted(set(scope)),
                 code_challenge, now, now + timedelta(seconds=ttl_seconds)))
        return code

    def redeem_authorization_code(self, code: object) -> CodeResult:
        """Consume a code: it works once. The caller then checks the client,
        redirect address and PKCE verifier against what is returned; a failed
        check leaves the code spent.

        A second presentation ends every token the first one produced.
        """
        if not tokens.is_kind(code, tokens.CODE):
            return CodeResult("unknown")
        code_hash = tokens.hash_value(code)  # type: ignore[arg-type]
        now = self._now()
        with self._cursor() as cursor:
            cursor.execute(
                "UPDATE public.oauth_authorization_codes SET consumed_at = %s "
                "WHERE code_hash = %s AND consumed_at IS NULL AND expires_at > %s "
                "RETURNING grant_id, family_id, redirect_uri, scope, code_challenge",
                (now, code_hash, now))
            row = cursor.fetchone()
            if row is None:
                return self._classify_dead_code(cursor, code_hash, now)
            cursor.execute(
                f"SELECT g.user_id, g.oauth_client_id, g.resource, c.client_id "
                f"FROM public.oauth_grants g {GRANT_JOINS} WHERE g.id = %s AND {LIVE_GRANT}",
                (row["grant_id"], now))
            grant = cursor.fetchone()
            if grant is None:
                return CodeResult("inactive")
            return CodeResult("ok", RedeemedCode(
                grant_id=str(row["grant_id"]), family_id=str(row["family_id"]),
                user_id=str(grant["user_id"]), oauth_client_id=str(grant["oauth_client_id"]),
                client_id=grant["client_id"], resource=grant["resource"],
                redirect_uri=row["redirect_uri"], scope=tuple(sorted(row["scope"])),
                code_challenge=row["code_challenge"]))

    def _classify_dead_code(self, cursor: Any, code_hash: str, now: datetime) -> CodeResult:
        cursor.execute(
            "SELECT grant_id, family_id, consumed_at FROM public.oauth_authorization_codes "
            "WHERE code_hash = %s", (code_hash,))
        row = cursor.fetchone()
        if row is None:
            return CodeResult("unknown")
        if row["consumed_at"] is None:
            return CodeResult("expired")
        cursor.execute(
            "UPDATE public.oauth_tokens SET revoked_at = %s WHERE family_id = %s AND revoked_at IS NULL",
            (now, row["family_id"]))
        self._audit(cursor, AuditEventType.OAUTH_REQUEST_REFUSED,
                    details={"reason": "code_reused", "grant_id": str(row["grant_id"]),
                             "tokens_revoked": max(cursor.rowcount, 0)})
        return CodeResult("reused")

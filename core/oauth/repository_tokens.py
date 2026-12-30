"""Access and refresh tokens: issue, rotate, resolve, revoke, purge."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Optional, Sequence

from core.oauth import tokens
from core.oauth.models import InternalToken, IssuedTokens, RotationResult, TokenInfo
from core.oauth.repository_base import _Base
from core.oauth.repository_grants import GRANT_JOINS, LIVE_GRANT
from models.auth import AuditEventType


class TokenQueries(_Base):
    def issue_tokens(self, *, grant_id: str, family_id: str, scope: Sequence[str],
                     access_ttl_seconds: int, refresh_ttl_seconds: int,
                     ip_address: Optional[str] = None, user_agent: Optional[str] = None,
                     ) -> Optional[IssuedTokens]:
        """First tokens of a family, after a code was redeemed. None when the
        grant is no longer live or does not cover ``scope``."""
        now = self._now()
        with self._cursor() as cursor:
            cursor.execute(
                f"SELECT g.id, g.user_id, g.oauth_client_id, g.resource, g.scope, g.expires_at "
                f"FROM public.oauth_grants g {GRANT_JOINS} WHERE g.id = %s AND {LIVE_GRANT} FOR UPDATE OF g",
                (grant_id, now))
            grant = cursor.fetchone()
            if grant is None or not set(scope) <= set(grant["scope"]):
                return None
            issued = self._insert_pair(cursor, grant_id=str(grant["id"]), family_id=family_id, scope=scope,
                                       now=now, access_ttl=access_ttl_seconds, refresh_ttl=refresh_ttl_seconds,
                                       hard_limit=grant["expires_at"])
            self._mark_used(cursor, grant["id"], grant["oauth_client_id"], now)
            self._audit(cursor, AuditEventType.OAUTH_TOKEN_ISSUED, user_id=str(grant["user_id"]),
                        details={"grant_id": str(grant["id"]), "oauth_client_id": str(grant["oauth_client_id"]),
                                 "resource": grant["resource"], "scope": list(issued.scope)},
                        ip_address=ip_address, user_agent=user_agent)
        return issued

    def rotate_refresh_token(self, token: object, *, client_id: str, access_ttl_seconds: int,
                             refresh_ttl_seconds: int, scope: Optional[Sequence[str]] = None,
                             resource: Optional[str] = None,
                             max_grant_age_seconds: Optional[int] = None,
                             ip_address: Optional[str] = None, user_agent: Optional[str] = None,
                             ) -> RotationResult:
        """Exchange a refresh token for a new pair. The old one is spent.

        Presenting a spent refresh token ends the grant: either the client or a
        thief is replaying it, and the two cannot be told apart. Two concurrent
        presentations serialise on the row lock, so exactly one succeeds.

        ``max_grant_age_seconds`` applies the administrator's current hard limit
        to a grant made under an older, longer one.
        """
        if not tokens.is_kind(token, tokens.REFRESH):
            return RotationResult("unknown")
        now = self._now()
        with self._cursor() as cursor:
            cursor.execute(
                f"""
                SELECT t.id, t.grant_id, t.family_id, t.scope, t.expires_at, t.consumed_at, t.revoked_at,
                       g.user_id, g.oauth_client_id, g.resource, g.consented_at,
                       g.expires_at AS grant_expires_at, g.revoked_at AS grant_revoked_at,
                       c.client_id, c.blocked, u.is_active
                FROM public.oauth_tokens t
                JOIN public.oauth_grants g ON g.id = t.grant_id {GRANT_JOINS}
                WHERE t.token_hash = %s AND t.kind = %s
                FOR UPDATE OF t, g
                """,
                (tokens.hash_value(token), tokens.REFRESH))  # type: ignore[arg-type]
            row = cursor.fetchone()
            if row is None:
                return RotationResult("unknown")
            grant_id = str(row["grant_id"])
            if row["client_id"] != client_id:
                return RotationResult("client_mismatch", grant_id=grant_id)
            if resource is not None and row["resource"] != resource:
                return RotationResult("resource_mismatch", grant_id=grant_id)  # RFC 8707: never re-targeted
            if row["consumed_at"] is not None:
                if row["grant_revoked_at"] is None:
                    cursor.execute(
                        "UPDATE public.oauth_grants SET revoked_at = %s, revoked_reason = 'refresh_reuse' "
                        "WHERE id = %s AND revoked_at IS NULL", (now, grant_id))
                    self._audit(cursor, AuditEventType.OAUTH_ACCESS_REVOKED,
                                details={"target": "grant", "reason": "refresh_reuse", "grant_id": grant_id,
                                         "oauth_client_id": str(row["oauth_client_id"]),
                                         "target_user_id": str(row["user_id"])},
                                ip_address=ip_address, user_agent=user_agent)
                return RotationResult("reused", grant_id=grant_id)
            if row["revoked_at"] is not None or row["grant_revoked_at"] is not None:
                return RotationResult("revoked", grant_id=grant_id)
            hard_limit = row["grant_expires_at"]
            if max_grant_age_seconds is not None:
                hard_limit = min(hard_limit, row["consented_at"] + timedelta(seconds=max_grant_age_seconds))
            if row["expires_at"] <= now or hard_limit <= now:
                return RotationResult("expired", grant_id=grant_id)
            if row["blocked"] or row["is_active"] is not True:
                return RotationResult("inactive", grant_id=grant_id)
            new_scope = tuple(sorted(set(scope))) if scope else tuple(sorted(row["scope"]))
            if not new_scope or not set(new_scope) <= set(row["scope"]):
                return RotationResult("scope", grant_id=grant_id)  # a refresh may narrow, never widen
            cursor.execute("UPDATE public.oauth_tokens SET consumed_at = %s WHERE id = %s", (now, row["id"]))
            issued = self._insert_pair(cursor, grant_id=grant_id, family_id=str(row["family_id"]),
                                       scope=new_scope, now=now, access_ttl=access_ttl_seconds,
                                       refresh_ttl=refresh_ttl_seconds, hard_limit=hard_limit)
            self._mark_used(cursor, grant_id, row["oauth_client_id"], now)
            self._audit(cursor, AuditEventType.OAUTH_TOKEN_REFRESHED, user_id=str(row["user_id"]),
                        details={"grant_id": grant_id, "oauth_client_id": str(row["oauth_client_id"]),
                                 "resource": row["resource"], "scope": list(new_scope)},
                        ip_address=ip_address, user_agent=user_agent)
        return RotationResult("ok", tokens=issued, grant_id=grant_id)

    def issue_internal_token(self, access_token: object, *, service_account_id: str,
                             ttl_seconds: int) -> InternalToken:
        """Exchange a live sign-in access token for an internal token (D2).

        Only the MCP server the token was issued for may do this: the caller's
        service account must be the one registered on the token's resource.
        The internal token carries the same person and scope, never outlives
        its parent, and dies with it (``resolve_token``).
        """
        if not tokens.is_kind(access_token, tokens.ACCESS):
            return InternalToken("unknown")
        now = self._now()
        with self._cursor() as cursor:
            cursor.execute(
                f"""
                SELECT t.id, t.grant_id, t.family_id, t.scope, t.expires_at,
                       r.service_account_id, r.enabled AS resource_enabled
                FROM public.oauth_tokens t
                JOIN public.oauth_grants g ON g.id = t.grant_id {GRANT_JOINS}
                LEFT JOIN public.oauth_resources r ON r.resource = g.resource
                WHERE t.token_hash = %s AND t.kind = %s AND t.revoked_at IS NULL AND t.expires_at > %s
                  AND {LIVE_GRANT}
                """,
                (tokens.hash_value(access_token), tokens.ACCESS, now, now))  # type: ignore[arg-type]
            parent = cursor.fetchone()
            if parent is None:
                return InternalToken("unknown")
            if (not parent["resource_enabled"] or parent["service_account_id"] is None
                    or str(parent["service_account_id"]) != str(service_account_id)):
                return InternalToken("wrong_server", grant_id=str(parent["grant_id"]))
            value = tokens.generate(tokens.INTERNAL)
            expires_at = min(now + timedelta(seconds=ttl_seconds), parent["expires_at"])
            scope = tuple(sorted(parent["scope"]))
            cursor.execute(
                "INSERT INTO public.oauth_tokens (token_hash, kind, grant_id, family_id, parent_id, scope, "
                "created_at, expires_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                (tokens.hash_value(value), tokens.INTERNAL, parent["grant_id"], parent["family_id"], parent["id"],
                 list(scope), now, expires_at))
        return InternalToken("ok", token=value, expires_at=expires_at, scope=scope,
                             grant_id=str(parent["grant_id"]))

    def resolve_token(self, token: object, kind: str = tokens.ACCESS) -> Optional[TokenInfo]:
        """The live token this value names, else None (one answer for unknown,
        expired, revoked, ended grant, blocked client and inactive person).

        An internal token is live only while the access token it stands for is.
        """
        if kind not in (tokens.ACCESS, tokens.INTERNAL) or not tokens.is_kind(token, kind):
            return None
        now = self._now()
        with self._cursor() as cursor:
            cursor.execute(
                f"""
                SELECT t.id, t.kind, t.grant_id, t.scope, t.expires_at, t.parent_id,
                       g.user_id, g.oauth_client_id, g.resource, c.client_id
                FROM public.oauth_tokens t
                JOIN public.oauth_grants g ON g.id = t.grant_id {GRANT_JOINS}
                LEFT JOIN public.oauth_tokens p ON p.id = t.parent_id
                WHERE t.token_hash = %s AND t.kind = %s AND t.revoked_at IS NULL AND t.expires_at > %s
                  AND {LIVE_GRANT}
                  AND (t.parent_id IS NULL OR (p.revoked_at IS NULL AND p.expires_at > %s))
                """,
                (tokens.hash_value(token), kind, now, now, now))  # type: ignore[arg-type]
            row = cursor.fetchone()
        if row is None:
            return None
        return TokenInfo(
            token_id=str(row["id"]), kind=row["kind"], grant_id=str(row["grant_id"]),
            user_id=str(row["user_id"]), oauth_client_id=str(row["oauth_client_id"]),
            client_id=row["client_id"], resource=row["resource"], scope=tuple(sorted(row["scope"])),
            expires_at=row["expires_at"], parent_id=str(row["parent_id"]) if row["parent_id"] else None)

    def revoke_token(self, token: object, *, client_id: Optional[str], ip_address: Optional[str] = None,
                     user_agent: Optional[str] = None) -> bool:
        """RFC 7009 for whoever holds the token. A refresh token takes its
        whole family with it; an access token only itself (and the internal
        tokens minted from it, which die with their parent).

        A ``client_id`` that is given must be the token's own. Without one the
        token alone is enough: clients are public, so holding the token is all
        any caller can prove, and revoking can only reduce access."""
        kind = tokens.kind_of(token)
        if kind not in (tokens.ACCESS, tokens.REFRESH):
            return False
        now = self._now()
        with self._cursor() as cursor:
            cursor.execute(
                f"SELECT t.id, t.family_id, t.grant_id, g.user_id, g.oauth_client_id "
                f"FROM public.oauth_tokens t JOIN public.oauth_grants g ON g.id = t.grant_id {GRANT_JOINS} "
                f"WHERE t.token_hash = %s AND t.kind = %s AND (%s::text IS NULL OR c.client_id = %s)",
                (tokens.hash_value(token), kind, client_id, client_id))  # type: ignore[arg-type]
            row = cursor.fetchone()
            if row is None:
                return False
            if kind == tokens.REFRESH:
                cursor.execute("UPDATE public.oauth_tokens SET revoked_at = %s "
                               "WHERE family_id = %s AND revoked_at IS NULL", (now, row["family_id"]))
            else:
                cursor.execute("UPDATE public.oauth_tokens SET revoked_at = %s "
                               "WHERE id = %s AND revoked_at IS NULL", (now, row["id"]))
            count = max(cursor.rowcount, 0)
            if count:
                self._audit(cursor, AuditEventType.OAUTH_ACCESS_REVOKED, user_id=str(row["user_id"]),
                            details={"target": "family" if kind == tokens.REFRESH else "token",
                                     "reason": "client_revoked", "grant_id": str(row["grant_id"]),
                                     "oauth_client_id": str(row["oauth_client_id"]), "count": count},
                            ip_address=ip_address, user_agent=user_agent)
        return True

    def resource_kind_of(self, value: object) -> Optional[str]:
        """The kind of resource this code or token was issued for, whatever its
        state; None when it is not one of ours. Spends nothing: it lets the token
        endpoint ask the right switch before a code or refresh token is used up."""
        if not isinstance(value, str) or not value:
            return None
        hashed = tokens.hash_value(value)
        with self._cursor() as cursor:
            cursor.execute(
                """
                SELECT COALESCE(r.kind, 'mcp') AS kind
                FROM public.oauth_grants g
                LEFT JOIN public.oauth_resources r ON r.resource = g.resource
                WHERE g.id IN (SELECT grant_id FROM public.oauth_tokens WHERE token_hash = %s
                               UNION ALL
                               SELECT grant_id FROM public.oauth_authorization_codes WHERE code_hash = %s)
                """, (hashed, hashed))
            row = cursor.fetchone()
        return row["kind"] if row else None

    def purge_expired(self, *, retain_seconds: int = 7 * 86400) -> dict[str, int]:
        """Delete codes and tokens that expired more than ``retain_seconds`` ago.
        A spent refresh token is kept until then so its reuse is still detected."""
        cutoff = self._now() - timedelta(seconds=retain_seconds)
        with self._cursor() as cursor:
            cursor.execute("DELETE FROM public.oauth_authorization_codes WHERE expires_at < %s", (cutoff,))
            codes = max(cursor.rowcount, 0)
            cursor.execute("DELETE FROM public.oauth_tokens WHERE expires_at < %s", (cutoff,))
            return {"codes": codes, "tokens": max(cursor.rowcount, 0)}

    # -- helpers -----------------------------------------------------------
    @staticmethod
    def _insert_pair(cursor: Any, *, grant_id: str, family_id: str, scope: Sequence[str], now: datetime,
                     access_ttl: int, refresh_ttl: int, hard_limit: datetime) -> IssuedTokens:
        """Neither token outlives the grant's hard limit."""
        scope = tuple(sorted(set(scope)))
        access, refresh = tokens.generate(tokens.ACCESS), tokens.generate(tokens.REFRESH)
        access_exp = min(now + timedelta(seconds=access_ttl), hard_limit)
        refresh_exp = min(now + timedelta(seconds=refresh_ttl), hard_limit)
        cursor.execute(
            "INSERT INTO public.oauth_tokens (token_hash, kind, grant_id, family_id, scope, created_at, expires_at) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s), (%s, %s, %s, %s, %s, %s, %s)",
            (tokens.hash_value(access), tokens.ACCESS, grant_id, family_id, list(scope), now, access_exp,
             tokens.hash_value(refresh), tokens.REFRESH, grant_id, family_id, list(scope), now, refresh_exp))
        return IssuedTokens(grant_id=grant_id, scope=scope, access_token=access, access_expires_at=access_exp,
                            refresh_token=refresh, refresh_expires_at=refresh_exp)

    @staticmethod
    def _mark_used(cursor: Any, grant_id: Any, oauth_client_id: Any, now: datetime) -> None:
        cursor.execute("UPDATE public.oauth_grants SET last_used_at = %s WHERE id = %s", (now, grant_id))
        cursor.execute("UPDATE public.oauth_clients SET last_used_at = %s WHERE id = %s", (now, oauth_client_id))

"""Callback orchestration after the ID token is validated (spec §5.4-5.6, §6-§8).

Order: groups overage + MFA first (no side effects on refusal), then identity
resolution (linked / expected link / link required / JIT), mapping, the
no-access rule, the GoTrue bridge, and the ``sso_sessions`` row.

The SSO path never calls ``AuthRepository.sync_external_identity``, so the
"first user becomes super admin" rule can never run here.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable, Mapping, Optional

from core.sso.bridge import GoTrueBridge
from core.sso.claims import mfa_satisfied
from core.sso.diagnostics import refusal_diagnostics
from core.sso.errors import SsoFlowError
from core.sso.linking import decide_for_existing_user, expected_link_missing, link_token_payload
from core.sso.mapping import apply_idp_access, desired_groups
from core.sso.models import Provider, SsoUser, VerifiedIdentity

logger = logging.getLogger(__name__)

Runner = Callable[..., Awaitable[Any]]
TokenDecoder = Callable[[str], Optional[Mapping[str, Any]]]


@dataclass(frozen=True)
class SignInOutcome:
    kind: str                                   # "session" | "link_required"
    user_id: Optional[str] = None
    session: Optional[Mapping[str, Any]] = None  # GoTrue session JSON (tokens)
    link_payload: Optional[Mapping[str, Any]] = None

    def __repr__(self) -> str:  # never print tokens
        return f"SignInOutcome(kind={self.kind!r}, user_id={self.user_id!r})"


def default_token_decoder(token: str) -> Optional[Mapping[str, Any]]:
    from core.identity import get_identity_provider

    validation = get_identity_provider().validate_token(token)
    return validation.claims if validation.active else None


def check_token_policy(provider: Provider, identity: VerifiedIdentity) -> None:
    """Refusals that need no database: overage and MFA."""
    if identity.values is None:
        raise SsoFlowError("groups_overage")
    if provider.require_mfa and not mfa_satisfied(identity, provider.acrs_value):
        raise SsoFlowError("mfa_missing")


def existing_user_refusal(decision_reason: str, user: SsoUser, provider: Provider,
                          identity: VerifiedIdentity, has_password: bool) -> SsoFlowError:
    """The precise refusal for an unlinked identity that matched an existing user.

    A verified address with no way to prove ownership gets its own browser code
    (``link_unavailable``): the address is the person's own, so saying an account
    exists leaks nothing a ``link_required`` would not. An unverified address
    keeps the generic ``not_allowed`` (review M2).
    """
    if decision_reason == "break_glass_account":
        return SsoFlowError("break_glass_account", detail="setup_super_admin_is_local_only")
    if not user.is_active:
        return SsoFlowError("link_not_possible", detail="account_inactive")
    if not identity.email_verified:
        return SsoFlowError("link_not_possible", detail="address_unverified")
    if not has_password:
        detail = "no_expected_link" if not expected_link_missing(provider, identity) \
            else "expected_link_not_eligible"
        return SsoFlowError("link_unavailable", detail=detail)
    return SsoFlowError(decision_reason or "no_access")


class SignInFlow:
    def __init__(self, store: Any, bridge: GoTrueBridge, *, run: Runner = asyncio.to_thread,
                 decode_access_token: Optional[TokenDecoder] = None,
                 now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> None:
        self._store = store
        self._bridge = bridge
        self._run = run
        self._decode = decode_access_token
        self._now = now

    async def _db(self, method: str, *args: Any, **kwargs: Any) -> Any:
        return await self._run(getattr(self._store, method), *args, **kwargs)

    # -- identity resolution ----------------------------------------------------
    async def _linked_user(self, provider: Provider, identity: VerifiedIdentity) -> Optional[SsoUser]:
        user_id = await self._db("find_identity_user_id", provider.id, identity.subject)
        if user_id is None:
            return None
        user = await self._db("get_sso_user", user_id)
        if user is None or not user.is_active:
            raise SsoFlowError("deactivated")
        if user.setup_super_admin:  # defence in depth: never linked by any path
            raise SsoFlowError("break_glass_account")
        return user

    async def _existing_user(self, provider: Provider, identity: VerifiedIdentity,
                             user: SsoUser) -> SignInOutcome | SsoUser:
        has_password = await self._db("has_password", user.supabase_id)
        decision = decide_for_existing_user(user, provider, identity, has_password)
        if decision.action == "expected_link":
            if await self._db("consume_expected_link", provider.id, user.id):
                linked = await self._db("create_identity", provider_id=provider.id, subject=identity.subject,
                                        tenant_id=identity.tenant_id, user_id=user.id,
                                        linked_via="admin_expected", email=identity.email)
                if not linked:
                    raise SsoFlowError("link_not_possible")
                return user
            decision = decide_for_existing_user(user, provider, replace(identity, xms_edov=False),
                                                has_password)
        if decision.action == "link_required":
            return SignInOutcome(kind="link_required", link_payload=link_token_payload(provider, identity, user))
        raise existing_user_refusal(decision.reason, user, provider, identity, has_password)

    async def _jit_user(self, provider: Provider, identity: VerifiedIdentity) -> SsoUser:
        if not provider.jit_provisioning:
            raise SsoFlowError("no_access", detail="jit_disabled")
        if not identity.email_verified:
            raise SsoFlowError("no_access", detail="address_unverified")
        allowed, refused = await self._run(desired_groups, self._store, provider.id, identity.values or ())
        if not allowed:
            raise SsoFlowError("no_access", detail="mapped_groups_above_ceiling" if refused else "no_mapped_value")
        # A GoTrue identity with this address but no app user could carry a password
        # someone else set: refuse rather than adopt it.
        if await self._db("gotrue_user_by_email", identity.email) is not None:
            raise SsoFlowError("gotrue_identity_exists")
        user_id = await self._db("create_jit_user", email=identity.email, display_name=identity.name,
                                 subject=identity.subject)
        if not await self._db("create_identity", provider_id=provider.id, subject=identity.subject,
                              tenant_id=identity.tenant_id, user_id=user_id, linked_via="jit",
                              email=identity.email):
            raise SsoFlowError("sign_in_failed")
        return await self._db("get_sso_user", user_id)

    async def _resolve_user(self, provider: Provider, identity: VerifiedIdentity) -> SignInOutcome | SsoUser:
        user = await self._linked_user(provider, identity)
        if user is not None:
            return user
        if not identity.email:
            raise SsoFlowError("email_missing")
        existing = await self._db("find_user_by_email", identity.email)
        if existing is not None:
            return await self._existing_user(provider, identity, existing)
        return await self._jit_user(provider, identity)

    # -- GoTrue -----------------------------------------------------------------
    async def _ensure_gotrue_user(self, user: SsoUser) -> str:
        if user.supabase_id:
            record = await self._bridge.get_user(user.supabase_id)
            if record is None:
                raise SsoFlowError("sign_in_failed")
            if (record.get("email") or "").lower() != user.email.lower():
                await self._bridge.update_email(user.supabase_id, user.email)
            return user.supabase_id
        existing = await self._db("gotrue_user_by_email", user.email)
        if existing is not None:
            # Same guard as JIT: never adopt a GoTrue identity that belongs to another
            # app user or carries a password this app user never had (review L1).
            if existing["app_user_id"] not in (None, user.id) or existing["has_password"]:
                raise SsoFlowError("gotrue_identity_exists")
            gotrue_id = existing["id"]
        else:
            gotrue_id = await self._bridge.create_user(user.email, user.display_name)
        await self._db("set_supabase_id", user.id, gotrue_id)
        return gotrue_id

    async def _record_session(self, provider: Provider, identity: VerifiedIdentity, user: SsoUser,
                              gotrue_id: str, session: Mapping[str, Any]) -> None:
        decode = self._decode or default_token_decoder
        claims = decode(str(session.get("access_token", "")))
        session_id = claims.get("session_id") if claims else None
        if not claims or str(claims.get("sub")) != gotrue_id or not session_id:
            raise SsoFlowError("sign_in_failed")
        now = self._now()
        expires = now + timedelta(hours=provider.max_session_hours) if provider.max_session_hours else None
        auth_time = datetime.fromtimestamp(identity.auth_time, timezone.utc) if identity.auth_time else None
        await self._db("insert_session", session_id=str(session_id), provider_id=provider.id, user_id=user.id,
                       mfa_satisfied=mfa_satisfied(identity, provider.acrs_value),
                       acrs=list(identity.acrs), amr=list(identity.amr), auth_time=auth_time,
                       expires_at=expires)

    # -- entry point --------------------------------------------------------------
    async def complete(self, provider: Provider, identity: VerifiedIdentity) -> SignInOutcome:
        """Run the sign-in; a refusal carries audit diagnostics of what the token held."""
        try:
            return await self._complete(provider, identity)
        except SsoFlowError as exc:
            if exc.diagnostics is not None:
                raise
            raise SsoFlowError(exc.reason, detail=exc.detail,
                               diagnostics=refusal_diagnostics(provider, identity)) from exc

    async def _complete(self, provider: Provider, identity: VerifiedIdentity) -> SignInOutcome:
        check_token_policy(provider, identity)
        resolved = await self._resolve_user(provider, identity)
        if isinstance(resolved, SignInOutcome):
            return resolved
        user = resolved
        await self._run(apply_idp_access, self._store, user_id=user.id, provider_id=provider.id,
                        values=identity.values or (), supabase_id=user.supabase_id)
        if not await self._db("user_has_access", user.id):
            raise SsoFlowError("no_access", detail="no_group_access")
        gotrue_id = await self._ensure_gotrue_user(user)
        session = await self._bridge.create_session(user.email)
        await self._record_session(provider, identity, user, gotrue_id, session)
        await self._db("touch_sign_in", provider.id, identity.subject, user.id)
        return SignInOutcome(kind="session", user_id=user.id, session=session)

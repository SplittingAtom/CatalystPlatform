"""In-memory IdentityProvider used to prove the CAT-196 seam.

Nothing here talks to Supabase/GoTrue: if the middleware and auth routes work
end to end with this fake swapped in, they depend only on the provider
interface.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping, Optional
from uuid import uuid4

from core.identity import (
    ExternalIdentity,
    IdentityProvider,
    OperationResult,
    ProviderHealth,
    SessionResult,
    TokenStatus,
    TokenValidation,
    verify_hmac_signature,
)


@dataclass
class _Account:
    external_id: str
    email: str
    password: str
    display_name: Optional[str] = None


@dataclass
class FakeIdentityProvider(IdentityProvider):
    """Deterministic provider: tokens are ``fake-token:<external_id>``."""

    webhook_secret: str = "fake-webhook-secret"
    expired_tokens: frozenset = frozenset()
    accounts: dict = field(default_factory=dict)
    calls: list = field(default_factory=list)

    name = "fake"

    # -- helpers ---------------------------------------------------------
    def add_account(self, email: str, password: str, display_name: Optional[str] = None,
                    external_id: Optional[str] = None) -> _Account:
        account = _Account(external_id or str(uuid4()), email, password, display_name)
        self.accounts[account.external_id] = account
        return account

    @staticmethod
    def token_for(account: _Account) -> str:
        return f"fake-token:{account.external_id}"

    def _by_email(self, email: str) -> Optional[_Account]:
        return next((a for a in self.accounts.values() if a.email == email), None)

    # -- IdentityProvider ------------------------------------------------
    @property
    def public_url(self) -> Optional[str]:
        return "https://idp.fake.test"

    def validate_token(self, token: str) -> TokenValidation:
        self.calls.append(("validate_token", token))
        if token in self.expired_tokens:
            return TokenValidation.expired()
        if not token.startswith("fake-token:"):
            return TokenValidation.invalid()
        account = self.accounts.get(token.split(":", 1)[1])
        if account is None:
            return TokenValidation.invalid()
        return TokenValidation(
            status=TokenStatus.ACTIVE,
            subject=account.external_id,
            email=account.email,
            display_name=account.display_name,
            expires_at=4_102_444_800,
            claims={"sub": account.external_id, "email": account.email},
        )

    async def get_user(self, external_id: str) -> Optional[ExternalIdentity]:
        self.calls.append(("get_user", external_id))
        account = self.accounts.get(external_id)
        if account is None:
            return None
        return ExternalIdentity(account.external_id, account.email, account.display_name)

    async def create_user(self, email: str, password: str,
                          display_name: Optional[str] = None) -> Optional[ExternalIdentity]:
        self.calls.append(("create_user", email))
        account = self.add_account(email, password, display_name)
        return ExternalIdentity(account.external_id, account.email, account.display_name)

    async def set_password(self, external_id: str, new_password: str) -> OperationResult:
        self.calls.append(("set_password", external_id))
        account = self.accounts.get(external_id)
        if account is None:
            return OperationResult(ok=False, error="unknown user")
        account.password = new_password
        return OperationResult(ok=True)

    async def delete_user(self, external_id: str) -> bool:
        self.calls.append(("delete_user", external_id))
        return self.accounts.pop(external_id, None) is not None

    def verify_webhook(self, headers: Mapping[str, str], body: bytes, *,
                       secret: Optional[str] = None) -> bool:
        self.calls.append(("verify_webhook", None))
        return verify_hmac_signature(
            secret if secret is not None else self.webhook_secret, headers, body
        )

    async def password_login(self, email: str, password: str) -> SessionResult:
        self.calls.append(("password_login", email))
        account = self._by_email(email)
        if account is None or account.password != password:
            return SessionResult(
                status_code=400,
                body={"error": "invalid_grant"},
                error="bad credentials",
            )
        return SessionResult(
            status_code=200,
            body={"access_token": self.token_for(account), "user": {"id": account.external_id}},
            subject=account.external_id,
        )

    async def refresh_session(self, refresh_token: str) -> SessionResult:
        self.calls.append(("refresh_session", None))
        return SessionResult(status_code=200, body={"access_token": "fake-token:refreshed"})

    async def get_session_user(self, access_token: str) -> SessionResult:
        self.calls.append(("get_session_user", None))
        result = self.validate_token(access_token)
        if not result.active:
            return SessionResult(status_code=401, body={"error": "invalid token"})
        return SessionResult(status_code=200, body={"id": result.subject, "email": result.email},
                             subject=result.subject)

    async def verify_password(self, email: str, password: str) -> bool:
        self.calls.append(("verify_password", email))
        account = self._by_email(email)
        return account is not None and account.password == password

    async def health_check(self) -> ProviderHealth:
        self.calls.append(("health_check", None))
        return ProviderHealth(healthy=True, endpoint=self.public_url)

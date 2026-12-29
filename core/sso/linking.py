"""Account linking (spec §6, C6, C8; port of Kobe linking.ts).

Email is never proof. An unlinked identity reaches an existing user only by

* **admin-expected link**: open expectation + verified address in an allowed
  domain + ``xms_edov: true`` (single use), or
* **local proof**: the next successful password sign-in *as that same user*
  in the same browser (link cookie) with the user's explicit confirmation;
  offered only for a verified Entra address.

The setup super admin is a permanent local break-glass account: nothing links
an Entra identity to it.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Mapping, Optional

from core.sso.claims import domain_of
from core.sso.models import Provider, SsoUser, VerifiedIdentity

logger = logging.getLogger(__name__)

LINK_TOKEN_KIND = "link"


@dataclass(frozen=True)
class ExistingUserDecision:
    """What to do with an unlinked identity whose address matches ``user``."""

    action: str          # "expected_link" | "link_required" | "refuse"
    reason: str = ""


def expected_link_missing(provider: Provider, identity: VerifiedIdentity) -> list[str]:
    """Which conditions for an admin-expected link the token failed (empty = eligible)."""
    if not identity.email:
        return ["email"]
    missing = []
    if domain_of(identity.email) not in {d.lower() for d in provider.allowed_email_domains}:
        missing.append("allowed_domain")
    if not identity.email_verified:
        missing.append("email_verified")
    if not identity.xms_edov:
        missing.append("xms_edov")
    return missing


def expected_link_eligible(provider: Provider, identity: VerifiedIdentity) -> bool:
    return not expected_link_missing(provider, identity)


def decide_for_existing_user(user: SsoUser, provider: Provider, identity: VerifiedIdentity,
                             user_has_password: bool) -> ExistingUserDecision:
    """Never an automatic link by email alone."""
    if user.setup_super_admin:
        return ExistingUserDecision("refuse", "break_glass_account")
    if not user.is_active:
        return ExistingUserDecision("refuse", "link_not_possible")
    if expected_link_eligible(provider, identity):
        return ExistingUserDecision("expected_link")
    if not user_has_password:
        return ExistingUserDecision("refuse", "link_not_possible")
    if not identity.email_verified:
        # An unverified address (outside allowed domains, guest, preferred_username)
        # must not even offer the link: it would be a phishing aid (review M2).
        return ExistingUserDecision("refuse", "link_not_possible")
    return ExistingUserDecision("link_required", "link_required")


def link_token_payload(provider: Provider, identity: VerifiedIdentity, user: SsoUser) -> dict[str, Any]:
    return {"provider_id": provider.id, "provider_name": provider.display_name, "subject": identity.subject,
            "tenant_id": identity.tenant_id, "email": identity.email, "target_user_id": user.id}


def link_by_local_proof(store: Any, payload: Mapping[str, Any], user: Optional[SsoUser]) -> bool:
    """Write the ``local_proof`` link when the password sign-in was the token's target user.

    Any mismatch (another user, address changed, provider disabled, break-glass
    account, either key already linked) discards the token and changes nothing.
    """
    if user is None or str(payload.get("target_user_id")) != user.id:
        return False
    if user.setup_super_admin or not user.is_active:
        return False
    if (payload.get("email") or "").lower() != (user.email or "").lower():
        return False
    provider = store.get_provider(str(payload.get("provider_id")))
    if provider is None or not provider.enabled:
        return False
    return bool(store.create_identity(
        provider_id=provider.id, subject=str(payload["subject"]), tenant_id=str(payload["tenant_id"]),
        user_id=user.id, linked_via="local_proof", email=payload.get("email")))


def can_unlink(user: SsoUser, identities_count: int) -> bool:
    """A user can't remove their only sign-in method (SSO-only with one identity)."""
    return not (user.is_idp_managed and identities_count <= 1)

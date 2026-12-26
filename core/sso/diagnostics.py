"""Audit-only diagnostics for a refused SSO sign-in.

Answers "why was I refused?" from the audit log without anyone decoding a
token: the address Catalyst used and where it came from, whether it counted as
verified, and the access values Entra sent. Never the token itself, and never
shown in the browser.
"""

from __future__ import annotations

from typing import Any

from core.sso.claims import domain_of
from core.sso.linking import expected_link_missing
from core.sso.models import Provider, VerifiedIdentity

MAX_VALUES_RECORDED = 20


def refusal_diagnostics(provider: Provider, identity: VerifiedIdentity) -> dict[str, Any]:
    domains = {d.lower() for d in provider.allowed_email_domains}
    email = identity.email
    return {
        "email": email,
        "email_source": identity.email_source,
        "email_domain_allowed": bool(email) and domain_of(email) in domains,
        "email_verified": identity.email_verified,
        "xms_edov": identity.xms_edov,
        "expected_link_missing": expected_link_missing(provider, identity),
        "access_claim": provider.access_claim,
        "access_values": list(identity.values or ())[:MAX_VALUES_RECORDED],
    }

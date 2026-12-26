"""Claims from a validated ID token: address, overage, access values, MFA (spec §5.4, §7, §8).

Port of Kobe claims.ts / mfa.ts for Entra only. Only ids, codes and booleans
leave this module in errors.
"""

from __future__ import annotations

import re
from typing import Any, Mapping, Optional

from core.sso.models import Provider, VerifiedIdentity

MFA_AMR_VALUES = frozenset({"mfa", "hwk", "swk", "fido", "otp", "sc"})
MAX_ACCESS_VALUES = 2000
_VALUE_MAX = 256
_LIST_MAX = 32
_ADDRESS = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f  ]")

Claims = Mapping[str, Any]


def _address(value: object) -> Optional[str]:
    if not isinstance(value, str):
        return None
    candidate = value.strip().lower()
    return candidate if len(candidate) <= 254 and _ADDRESS.match(candidate) else None


def domain_of(address: str) -> str:
    return address.rsplit("@", 1)[-1].lower()


def address_of(claims: Claims, provider: Provider) -> tuple[Optional[str], bool]:
    """(address, verified).

    ``email`` only when ``xms_edov`` is true (users can edit their own email:
    the nOAuth takeover); else the UPN (``upn``, then ``preferred_username``).
    Verified iff the address's domain is in ``allowed_email_domains``; a guest
    (``#ext#``) or a ``preferred_username`` fallback is never verified.
    """
    domains = {d.lower() for d in provider.allowed_email_domains}
    if claims.get("xms_edov") is True:
        email = _address(claims.get("email"))
        if email is not None:
            return email, domain_of(email) in domains
    upn = _address(claims.get("upn"))
    from_upn = upn is not None
    address = upn or _address(claims.get("preferred_username"))
    if address is None:
        return None, False
    guest = "#ext#" in address
    return address, from_upn and not guest and domain_of(address) in domains


def address_source(claims: Claims) -> str:
    """Which claim ``address_of`` took the address from (for refusal diagnostics)."""
    if claims.get("xms_edov") is True and _address(claims.get("email")) is not None:
        return "email"
    if _address(claims.get("upn")) is not None:
        return "upn"
    if _address(claims.get("preferred_username")) is not None:
        return "preferred_username"
    return "none"


def _name(claims: Claims) -> Optional[str]:
    raw = claims.get("name")
    if not isinstance(raw, str):
        return None
    cleaned = _CONTROL.sub(" ", raw).strip()[:100]
    return cleaned or None


def is_groups_overage(claims: Claims) -> bool:
    names = claims.get("_claim_names")
    if isinstance(names, Mapping) and "groups" in names:
        return True
    return claims.get("hasgroups") in (True, "true")


def access_values(claims: Claims, access_claim: str) -> Optional[tuple[str, ...]]:
    """Clean, de-duplicated access values; None on a groups overage."""
    if access_claim == "groups" and is_groups_overage(claims):
        return None
    raw = claims.get(access_claim)
    if not isinstance(raw, list):
        return ()
    if len(raw) > MAX_ACCESS_VALUES:
        return None
    clean = [v for v in raw if isinstance(v, str) and 0 < len(v) <= _VALUE_MAX]
    return tuple(dict.fromkeys(clean))


def _short_strings(value: object) -> tuple[str, ...]:
    items = [value] if isinstance(value, str) else value
    if not isinstance(items, list):
        return ()
    return tuple(v for v in items if isinstance(v, str) and len(v) <= 64)[:_LIST_MAX]


def identity_from_claims(claims: Claims, provider: Provider) -> VerifiedIdentity:
    """Build the identity from claims already validated by ``oidc.validate_id_token``."""
    address, verified = address_of(claims, provider)
    auth_time = claims.get("auth_time")
    return VerifiedIdentity(
        subject=str(claims["oid"]),
        tenant_id=str(claims["tid"]).lower(),
        email=address,
        email_verified=verified,
        xms_edov=claims.get("xms_edov") is True,
        name=_name(claims),
        values=access_values(claims, provider.access_claim),
        amr=_short_strings(claims.get("amr")),
        acrs=_short_strings(claims.get("acrs")),
        auth_time=int(auth_time) if isinstance(auth_time, (int, float)) else None,
        email_source=address_source(claims),
    )


def mfa_satisfied(identity: VerifiedIdentity, acrs_value: str) -> bool:
    """``acrs`` contains the provider's context, or ``amr`` names a second factor."""
    if acrs_value and acrs_value in identity.acrs:
        return True
    return bool(MFA_AMR_VALUES.intersection(identity.amr))

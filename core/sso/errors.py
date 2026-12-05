"""SSO error types. Messages carry codes only — never token or claim content."""

from __future__ import annotations

# Codes the browser may see on /login?sso_error=<code> (fixed set; spec §5.6).
BROWSER_CODES = frozenset({
    "state_invalid", "token_invalid", "tenant_mismatch", "not_allowed", "mfa_missing",
    "deactivated", "groups_overage", "provider_unavailable", "sso_disabled",
})

# Precise audit reasons that reach the browser under a coarser code.
_BROWSER_CODE_FOR_REASON = {
    "no_access": "not_allowed",
    "link_required": "not_allowed",
    "link_not_possible": "not_allowed",
    "break_glass_account": "not_allowed",
    "email_missing": "not_allowed",
    "gotrue_identity_exists": "not_allowed",
    "idp_access_denied": "not_allowed",
    "idp_error": "provider_unavailable",
    "idp_unreachable": "provider_unavailable",
    "sign_in_failed": "provider_unavailable",
}


def browser_code(reason: str) -> str:
    if reason in BROWSER_CODES:
        return reason
    return _BROWSER_CODE_FOR_REASON.get(reason, "provider_unavailable")


class SsoFlowError(Exception):
    """The sign-in flow stopped; ``reason`` is the audit reason."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason

    @property
    def code(self) -> str:
        return browser_code(self.reason)


class SsoConfigError(Exception):
    """A provider configuration was refused (admin API: 400/409 {code, message})."""

    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(code)
        self.code = code
        self.message = message
        self.status = status

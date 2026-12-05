"""SSO error types. Messages carry codes only — never token or claim content."""

from __future__ import annotations

from typing import Any, Mapping, Optional

# Codes the browser may see on /login?sso_error=<code> (fixed set; spec §5.6).
BROWSER_CODES = frozenset({
    "state_invalid", "token_invalid", "tenant_mismatch", "not_allowed", "mfa_missing",
    "deactivated", "groups_overage", "provider_unavailable", "sso_disabled", "link_unavailable",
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
    """The sign-in flow stopped; ``reason`` is the audit reason.

    ``detail`` is a finer audit-only code (why ``no_access``, why no link) and
    ``diagnostics`` what the token carried. Both go to the audit log, never to
    the browser.
    """

    def __init__(self, reason: str, detail: Optional[str] = None,
                 diagnostics: Optional[Mapping[str, Any]] = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.detail = detail
        self.diagnostics = dict(diagnostics) if diagnostics is not None else None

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

"""Entra ID single sign-on (OIDC) — spec docs/specs/entra-sso-oidc.md (CAT-297..302).

First-party authorization-code flow (PKCE, state, nonce) that ends in an
ordinary GoTrue session. Modules:

* ``config``      env configuration (one place)
* ``issuer``      tenant / issuer checks (multi-tenant refusal)
* ``sealing``     Fernet sealing for the state cookie, one-time payloads, secrets
* ``return_to``   open-redirect-safe ``returnTo``
* ``discovery``   OIDC discovery + JWKS cache
* ``oidc``        authorize URL, code exchange, ID token validation
* ``claims``      address, overage, access values, MFA
* ``repository``  all SQL (schema-qualified ``public.*`` / ``auth.*``)
* ``mapping``     ``apply_idp_access`` + the escalation ceiling + C11 seed
* ``linking``     account-linking rules
* ``bridge``      GoTrue session bridge
* ``sign_in``     callback orchestration
* ``sessions``    session caps, purges, revocation
* ``bootstrap``   secret-managed providers + kill-switch purge at start-up

Nothing here stores or logs Entra tokens or claims beyond ids.
"""

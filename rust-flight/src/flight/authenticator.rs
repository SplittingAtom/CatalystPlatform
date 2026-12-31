//! Credential authentication for the Flight (gRPC) and HTTP servers (CAT-197).
//!
//! One `Authenticator`, shared by both servers, selected by `FLIGHT_AUTH_MODE`:
//!
//! * `introspection` (default): every credential type is validated through
//!   `POST /auth/introspect` and yields a [`Principal`] that Shield uses
//!   directly (no second group-resolution call).
//! * `local_jwt` (deprecated, one release): the pre-CAT-197 path. HS256 JWTs
//!   are validated locally and Shield groups are resolved per user by the
//!   query executor's `GroupResolver`. API keys are not accepted.

use std::net::IpAddr;
use std::sync::Arc;
use tracing::{debug, warn};

use crate::config::{AuthConfig, AuthMode};
use crate::flight::auth::JwtValidator;
use crate::flight::introspection::{Credential, IntrospectionClient, Principal};

/// The result of authenticating a request.
#[derive(Clone, Default)]
pub struct AuthOutcome {
    /// The caller's credential, forwarded as `Authorization: Bearer` on
    /// catalog calls made on its behalf (JWT or API key; the Python API
    /// accepts both). Only decoded as a JWT on the local_jwt Shield path.
    pub token: Option<String>,
    /// The introspected principal (introspection mode only).
    pub principal: Option<Principal>,
}

impl std::fmt::Debug for AuthOutcome {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        // Never print the credential.
        f.debug_struct("AuthOutcome")
            .field("token", &self.token.as_ref().map(|_| "<redacted>"))
            .field("principal", &self.principal)
            .finish()
    }
}

/// Why a request was not authenticated. Messages are deliberately generic.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum AuthFailure {
    /// No usable credential in the request.
    Missing,
    /// The credential is not active (expired, revoked, unknown, malformed).
    Invalid,
    /// The introspection endpoint could not answer.
    Unavailable,
}

impl AuthFailure {
    pub fn message(&self) -> &'static str {
        match self {
            Self::Missing => "Authentication required",
            Self::Invalid => "Invalid or expired credentials",
            Self::Unavailable => "Authentication service unavailable",
        }
    }
}

pub enum Authenticator {
    Introspection(IntrospectionClient),
    LocalJwt(JwtValidator),
}

impl Authenticator {
    /// Build the authenticator for this config; `None` when auth is disabled.
    pub fn from_config(config: &AuthConfig) -> anyhow::Result<Option<Arc<Self>>> {
        if !config.enabled {
            warn!("Authentication is DISABLED - all requests will be accepted");
            return Ok(None);
        }
        let authenticator = match config.mode {
            AuthMode::Introspection => Self::Introspection(IntrospectionClient::new(config)?),
            AuthMode::LocalJwt => {
                warn!("FLIGHT_AUTH_MODE=local_jwt is deprecated and will be removed next release");
                let secret = config.jwt_secret.as_ref().ok_or_else(|| {
                    anyhow::anyhow!("SUPABASE_JWT_SECRET required for FLIGHT_AUTH_MODE=local_jwt")
                })?;
                Self::LocalJwt(JwtValidator::new(secret, &config.jwt_audience)?)
            }
        };
        Ok(Some(Arc::new(authenticator)))
    }

    pub fn mode(&self) -> AuthMode {
        match self {
            Self::Introspection(_) => AuthMode::Introspection,
            Self::LocalJwt(_) => AuthMode::LocalJwt,
        }
    }

    /// The end client's IP for an HTTP request: X-Forwarded-For is trusted
    /// only with a matching edge header (CAT-204); otherwise `peer`.
    pub fn resolve_client_ip(
        &self,
        edge_header: Option<&str>,
        forwarded_for: Option<&str>,
        peer: Option<IpAddr>,
    ) -> Option<IpAddr> {
        match self {
            Self::Introspection(client) => crate::flight::introspection::client_ip(
                edge_header,
                forwarded_for,
                peer,
                client.edge_secret(),
            ),
            Self::LocalJwt(_) => peer,
        }
    }

    /// Authenticate the credential a request carried. Fails closed.
    ///
    /// `client_ip` is the end client's address (forwarded to introspection
    /// so its rate limits apply per client).
    pub async fn authenticate(
        &self,
        credential: Option<Credential>,
        client_ip: Option<IpAddr>,
    ) -> Result<AuthOutcome, AuthFailure> {
        let credential = credential.ok_or(AuthFailure::Missing)?;
        match self {
            Self::Introspection(client) => match client.introspect(&credential, client_ip).await {
                Ok(Some(principal)) => Ok(AuthOutcome {
                    token: Some(credential.secret().to_string()),
                    principal: Some(principal),
                }),
                Ok(None) => Err(AuthFailure::Invalid),
                Err(e) => {
                    warn!("Introspection unavailable, denying request: {}", e);
                    Err(AuthFailure::Unavailable)
                }
            },
            Self::LocalJwt(validator) => {
                // The legacy path has no API-key support.
                let token = credential.bearer_token().ok_or(AuthFailure::Invalid)?;
                validator.validate(token).map_err(|e| {
                    debug!("Local JWT validation failed: {}", e);
                    AuthFailure::Invalid
                })?;
                Ok(AuthOutcome {
                    token: Some(token.to_string()),
                    principal: None,
                })
            }
        }
    }
}

/// Outcome for a request when auth is disabled: pass any credential through
/// unvalidated for downstream catalog calls, as before CAT-197 (the legacy
/// Shield path may still decode it as a JWT).
pub fn unauthenticated_outcome(credential: Option<Credential>) -> AuthOutcome {
    AuthOutcome {
        token: credential.map(|c| c.secret().to_string()),
        principal: None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use chrono::Utc;
    use jsonwebtoken::{encode, EncodingKey, Header};

    const SECRET: &str = "super-secret-jwt-key-for-testing-purposes";

    fn local_config() -> AuthConfig {
        AuthConfig {
            mode: AuthMode::LocalJwt,
            jwt_secret: Some(SECRET.to_string()),
            ..AuthConfig::default()
        }
    }

    fn jwt(exp_offset: i64) -> String {
        let now = Utc::now().timestamp();
        let claims = crate::flight::auth::Claims {
            sub: "u-1".into(),
            aud: Some("authenticated".into()),
            exp: now + exp_offset,
            iat: now,
            email: None,
            role: None,
            app_metadata: None,
            user_metadata: None,
        };
        encode(
            &Header::default(),
            &claims,
            &EncodingKey::from_secret(SECRET.as_bytes()),
        )
        .unwrap()
    }

    #[test]
    fn default_mode_is_introspection() {
        let a = Authenticator::from_config(&AuthConfig::default())
            .unwrap()
            .unwrap();
        assert_eq!(a.mode(), AuthMode::Introspection);
    }

    #[test]
    fn disabled_auth_builds_no_authenticator() {
        let config = AuthConfig {
            enabled: false,
            ..AuthConfig::default()
        };
        assert!(Authenticator::from_config(&config).unwrap().is_none());
    }

    #[test]
    fn local_jwt_flag_selects_fallback_and_needs_secret() {
        let a = Authenticator::from_config(&local_config())
            .unwrap()
            .unwrap();
        assert_eq!(a.mode(), AuthMode::LocalJwt);
        let no_secret = AuthConfig {
            jwt_secret: None,
            ..local_config()
        };
        assert!(Authenticator::from_config(&no_secret).is_err());
    }

    #[tokio::test]
    async fn local_jwt_accepts_valid_and_rejects_expired() {
        let a = Authenticator::from_config(&local_config())
            .unwrap()
            .unwrap();
        let ok = a
            .authenticate(Some(Credential::Bearer(jwt(3600))), None)
            .await
            .unwrap();
        assert!(ok.token.is_some() && ok.principal.is_none());
        let expired = a
            .authenticate(Some(Credential::Bearer(jwt(-3600))), None)
            .await;
        assert_eq!(expired.unwrap_err(), AuthFailure::Invalid);
    }

    #[tokio::test]
    async fn local_jwt_rejects_api_keys() {
        let a = Authenticator::from_config(&local_config())
            .unwrap()
            .unwrap();
        let r = a
            .authenticate(Some(Credential::ApiKey("sk_live_x".into())), None)
            .await;
        assert_eq!(r.unwrap_err(), AuthFailure::Invalid);
    }

    #[tokio::test]
    async fn missing_credential_is_rejected_in_both_modes() {
        for config in [AuthConfig::default(), local_config()] {
            let a = Authenticator::from_config(&config).unwrap().unwrap();
            assert_eq!(
                a.authenticate(None, None).await.unwrap_err(),
                AuthFailure::Missing
            );
        }
    }

    #[tokio::test]
    async fn introspection_unreachable_fails_closed() {
        let config = AuthConfig {
            introspection_url: "http://127.0.0.1:1/auth/introspect".into(),
            ..AuthConfig::default()
        };
        let a = Authenticator::from_config(&config).unwrap().unwrap();
        let r = a
            .authenticate(Some(Credential::ApiKey("sk_live_x".into())), None)
            .await;
        assert_eq!(r.unwrap_err(), AuthFailure::Unavailable);
    }

    #[test]
    fn auth_outcome_debug_redacts_credential() {
        let o = AuthOutcome {
            token: Some("sk_live_secret".into()),
            principal: None,
        };
        assert!(!format!("{:?}", o).contains("sk_live_secret"));
    }

    #[test]
    fn disabled_auth_passes_bearer_through() {
        let o = unauthenticated_outcome(Some(Credential::Bearer("t".into())));
        assert_eq!(o.token.as_deref(), Some("t"));
        assert_eq!(
            unauthenticated_outcome(Some(Credential::ApiKey("k".into())))
                .token
                .as_deref(),
            Some("k")
        );
        assert!(unauthenticated_outcome(None).token.is_none());
    }
}

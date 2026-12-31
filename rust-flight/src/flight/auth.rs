//! JWT authentication for the Flight server.
//!
//! This module validates JWT tokens using the shared SUPABASE_JWT_SECRET,
//! enabling seamless authentication between the Python API and Rust Flight server.

use anyhow::{Context, Result};
use jsonwebtoken::{decode, Algorithm, DecodingKey, Validation};
use serde::{Deserialize, Serialize};
use tracing::{debug, warn};

/// JWT claims structure matching Supabase/GoTrue tokens.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Claims {
    /// Subject (user ID)
    pub sub: String,

    /// Audience
    #[serde(default)]
    pub aud: Option<String>,

    /// Expiration time (Unix timestamp)
    pub exp: i64,

    /// Issued at time (Unix timestamp)
    pub iat: i64,

    /// User email (GoTrue specific)
    #[serde(default)]
    pub email: Option<String>,

    /// User role
    #[serde(default)]
    pub role: Option<String>,

    /// App metadata from Supabase
    #[serde(default)]
    pub app_metadata: Option<serde_json::Value>,

    /// User metadata from Supabase
    #[serde(default)]
    pub user_metadata: Option<serde_json::Value>,
}

/// Verify an HS256 JWT (signature + expiry) and apply the audience rule:
/// an `aud` that is present must equal `expected_aud` (string, or one entry of
/// an array); a token with no `aud` key is accepted (null/empty are rejected). An empty `expected_aud`
/// disables the rule. Shared by every JWT decode in this crate (CAT-202).
pub fn decode_checked<T: serde::de::DeserializeOwned>(
    token: &str,
    key: &DecodingKey,
    expected_aud: &str,
) -> std::result::Result<T, jsonwebtoken::errors::Error> {
    use jsonwebtoken::errors::ErrorKind;

    let mut validation = Validation::new(Algorithm::HS256);
    validation.validate_aud = false;
    validation.validate_exp = true;
    let claims = decode::<serde_json::Value>(token, key, &validation)?.claims;

    if !expected_aud.is_empty() {
        let ok = match claims.get("aud") {
            // Only an ABSENT key falls back; null/""/[] are present (L1).
            None => true,
            Some(serde_json::Value::String(a)) => a == expected_aud,
            Some(serde_json::Value::Array(items)) => {
                items.iter().any(|i| i.as_str() == Some(expected_aud))
            }
            Some(_) => false,
        };
        if !ok {
            return Err(ErrorKind::InvalidAudience.into());
        }
    }
    serde_json::from_value(claims).map_err(|e| ErrorKind::Json(std::sync::Arc::new(e)).into())
}

/// JWT validator for Flight server authentication.
pub struct JwtValidator {
    decoding_key: DecodingKey,
    /// Expected audience; empty disables the audience rule.
    audience: String,
}

impl JwtValidator {
    /// Create a new JWT validator.
    ///
    /// # Arguments
    /// * `secret` - The JWT secret (shared SUPABASE_JWT_SECRET)
    /// * `audience` - Expected audience claim (typically "authenticated")
    pub fn new(secret: &str, audience: &str) -> Result<Self> {
        if secret.len() < 32 {
            warn!("JWT secret is shorter than recommended (32+ characters)");
        }

        let decoding_key = DecodingKey::from_secret(secret.as_bytes());

        Ok(Self {
            decoding_key,
            audience: audience.to_string(),
        })
    }

    /// Validate a JWT token.
    ///
    /// Returns the decoded claims if valid. A token whose `aud` is present
    /// must match the expected audience; only a token with NO `aud` is
    /// accepted on signature and expiry alone (CAT-202).
    pub fn validate(&self, token: &str) -> Result<Claims> {
        debug!("Validating JWT token");
        let claims: Claims = decode_checked(token, &self.decoding_key, &self.audience)
            .map_err(|e| anyhow::anyhow!("Token validation failed: {}", e))?;
        debug!("Token validated successfully for user: {}", claims.sub);
        Ok(claims)
    }

    /// Extract user ID from a validated token.
    pub fn get_user_id(&self, token: &str) -> Result<String> {
        let claims = self.validate(token)?;
        Ok(claims.sub)
    }

    /// Check if a token is valid (convenience method).
    pub fn is_valid(&self, token: &str) -> bool {
        self.validate(token).is_ok()
    }
}

/// Extract Bearer token from Authorization header.
pub fn extract_bearer_token(auth_header: &str) -> Option<&str> {
    auth_header.strip_prefix("Bearer ")
}

#[cfg(test)]
mod tests {
    use super::*;
    use chrono::Utc;
    use jsonwebtoken::{encode, EncodingKey, Header};

    fn create_test_token(secret: &str, exp_offset: i64) -> String {
        let now = Utc::now().timestamp();
        let claims = Claims {
            sub: "test-user-id".to_string(),
            aud: Some("authenticated".to_string()),
            exp: now + exp_offset,
            iat: now,
            email: Some("test@example.com".to_string()),
            role: Some("authenticated".to_string()),
            app_metadata: None,
            user_metadata: None,
        };

        encode(
            &Header::default(),
            &claims,
            &EncodingKey::from_secret(secret.as_bytes()),
        )
        .unwrap()
    }

    #[test]
    fn test_valid_token() {
        let secret = "super-secret-jwt-key-for-testing-purposes";
        let validator = JwtValidator::new(secret, "authenticated").unwrap();

        // Create a valid token (expires in 1 hour)
        let token = create_test_token(secret, 3600);

        let claims = validator.validate(&token).unwrap();
        assert_eq!(claims.sub, "test-user-id");
        assert_eq!(claims.email, Some("test@example.com".to_string()));
    }

    fn token_with_aud(secret: &str, aud: Option<serde_json::Value>) -> String {
        let now = Utc::now().timestamp();
        let mut claims = serde_json::json!({"sub": "u", "exp": now + 3600, "iat": now});
        if let Some(a) = aud {
            claims["aud"] = a;
        }
        encode(
            &Header::default(),
            &claims,
            &EncodingKey::from_secret(secret.as_bytes()),
        )
        .unwrap()
    }

    #[test]
    fn aud_present_but_wrong_is_rejected_absent_is_accepted() {
        let secret = "super-secret-jwt-key-for-testing-purposes";
        let v = JwtValidator::new(secret, "authenticated").unwrap();
        assert!(v
            .validate(&token_with_aud(secret, Some(serde_json::json!("other"))))
            .is_err());
        assert!(v
            .validate(&token_with_aud(secret, Some(serde_json::json!(["x", "y"]))))
            .is_err());
        assert!(v
            .validate(&token_with_aud(
                secret,
                Some(serde_json::json!("authenticated"))
            ))
            .is_ok());
        assert!(v.validate(&token_with_aud(secret, None)).is_ok());
    }

    #[test]
    fn aud_present_but_empty_or_null_is_rejected() {
        let secret = "super-secret-jwt-key-for-testing-purposes";
        let v = JwtValidator::new(secret, "authenticated").unwrap();
        for aud in [
            serde_json::json!(""),
            serde_json::json!([]),
            serde_json::Value::Null,
        ] {
            assert!(
                v.validate(&token_with_aud(secret, Some(aud.clone())))
                    .is_err(),
                "aud {aud}"
            );
        }
    }

    #[test]
    fn decode_checked_applies_the_same_rule_to_any_claims_type() {
        #[derive(serde::Deserialize)]
        struct C {
            sub: String,
        }
        let secret = "super-secret-jwt-key-for-testing-purposes";
        let key = DecodingKey::from_secret(secret.as_bytes());
        let bad = token_with_aud(secret, Some(serde_json::json!("other")));
        assert!(decode_checked::<C>(&bad, &key, "authenticated").is_err());
        let ok = token_with_aud(secret, Some(serde_json::json!(["authenticated"])));
        assert_eq!(
            decode_checked::<C>(&ok, &key, "authenticated").unwrap().sub,
            "u"
        );
        assert!(decode_checked::<C>(&token_with_aud(secret, None), &key, "authenticated").is_ok());
    }

    #[test]
    fn test_expired_token() {
        let secret = "super-secret-jwt-key-for-testing-purposes";
        let validator = JwtValidator::new(secret, "authenticated").unwrap();

        // Create an expired token (expired 1 hour ago)
        let token = create_test_token(secret, -3600);

        assert!(validator.validate(&token).is_err());
    }

    #[test]
    fn test_wrong_secret() {
        let secret = "super-secret-jwt-key-for-testing-purposes";
        let wrong_secret = "different-secret-key";
        let validator = JwtValidator::new(wrong_secret, "authenticated").unwrap();

        let token = create_test_token(secret, 3600);

        assert!(validator.validate(&token).is_err());
    }

    #[test]
    fn test_extract_bearer_token() {
        assert_eq!(extract_bearer_token("Bearer abc123"), Some("abc123"));
        assert_eq!(
            extract_bearer_token("bearer abc123"),
            None // Case sensitive
        );
        assert_eq!(extract_bearer_token("abc123"), None);
    }
}

//! JWT authentication for the Flight server.
//!
//! This module validates JWT tokens using the shared SUPABASE_JWT_SECRET,
//! enabling seamless authentication between the Python API and Rust Flight server.

use anyhow::{Context, Result};
use jsonwebtoken::{decode, DecodingKey, Validation, Algorithm};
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

/// JWT validator for Flight server authentication.
pub struct JwtValidator {
    decoding_key: DecodingKey,
    validation: Validation,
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

        // Configure validation
        let mut validation = Validation::new(Algorithm::HS256);

        // GoTrue may not always include the audience claim
        // Match Python behavior: try with audience first, then without
        if !audience.is_empty() {
            validation.set_audience(&[audience]);
        } else {
            validation.validate_aud = false;
        }

        // Require expiration claim
        validation.validate_exp = true;

        Ok(Self {
            decoding_key,
            validation,
        })
    }

    /// Validate a JWT token.
    ///
    /// Returns the decoded claims if valid.
    pub fn validate(&self, token: &str) -> Result<Claims> {
        debug!("Validating JWT token");

        // First try with audience validation
        match decode::<Claims>(token, &self.decoding_key, &self.validation) {
            Ok(token_data) => {
                debug!("Token validated successfully for user: {}", token_data.claims.sub);
                return Ok(token_data.claims);
            }
            Err(e) => {
                // If audience validation failed, try without it
                // This matches the Python API behavior for GoTrue tokens
                if e.to_string().contains("InvalidAudience") || e.to_string().contains("MissingClaim") {
                    debug!("Retrying validation without audience check");
                    let mut relaxed_validation = self.validation.clone();
                    relaxed_validation.validate_aud = false;

                    match decode::<Claims>(token, &self.decoding_key, &relaxed_validation) {
                        Ok(token_data) => {
                            debug!("Token validated (without aud) for user: {}", token_data.claims.sub);
                            return Ok(token_data.claims);
                        }
                        Err(e) => {
                            return Err(anyhow::anyhow!("Token validation failed: {}", e));
                        }
                    }
                }
                return Err(anyhow::anyhow!("Token validation failed: {}", e));
            }
        }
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
    use jsonwebtoken::{encode, EncodingKey, Header};
    use chrono::Utc;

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
        assert_eq!(
            extract_bearer_token("Bearer abc123"),
            Some("abc123")
        );
        assert_eq!(
            extract_bearer_token("bearer abc123"),
            None // Case sensitive
        );
        assert_eq!(extract_bearer_token("abc123"), None);
    }
}

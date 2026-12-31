//! Configuration module for the Catalyst Flight server.
//!
//! Loads configuration from environment variables with sensible defaults.

use anyhow::{Context, Result};
use serde::Deserialize;
use std::env;

/// Server configuration loaded from environment variables.
#[derive(Debug, Clone, Deserialize)]
pub struct Config {
    /// Flight server configuration
    pub flight: FlightConfig,

    /// HTTP server configuration
    pub http: HttpConfig,

    /// Iceberg REST Catalog configuration
    pub catalog: CatalogConfig,

    /// S3 storage configuration (fallback)
    pub s3: S3Config,

    /// Authentication configuration
    pub auth: AuthConfig,

    /// Shield (data policies) configuration
    pub shield: ShieldConfig,

    /// Group resolution configuration
    pub groups: GroupConfig,
}

#[derive(Debug, Clone, Deserialize)]
pub struct FlightConfig {
    /// Host to bind to
    pub host: String,

    /// Port to listen on
    pub port: u16,

    /// Maximum message size in bytes (default: 64MB)
    pub max_message_size: usize,

    /// Batch size for streaming results
    pub batch_size: usize,
}

#[derive(Debug, Clone, Deserialize)]
pub struct HttpConfig {
    /// Host to bind to
    pub host: String,

    /// Port to listen on
    pub port: u16,
}

#[derive(Debug, Clone, Deserialize)]
pub struct CatalogConfig {
    /// Iceberg REST Catalog URI (Python API)
    pub rest_uri: String,

    /// Catalog prefix (e.g., "catalyst")
    pub prefix: String,

    /// Request timeout in seconds
    pub timeout_seconds: u64,
}

#[derive(Debug, Clone, Deserialize)]
pub struct S3Config {
    /// S3 endpoint URL (for fallback)
    pub endpoint: String,

    /// S3 region
    pub region: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct ShieldConfig {
    /// Shield service URL
    pub url: String,

    /// Whether data policy evaluation is enabled
    pub enabled: bool,

    /// On a Shield error/timeout: fail OPEN (allow all, data may leak) when
    /// true, or fail CLOSED (deny the query) when false. Defaults to false to
    /// match the Python query path's fail-closed contract (CAT-118) so a Shield
    /// outage cannot silently bypass masking/row-filters on the data plane.
    pub fail_open: bool,
}

/// How the Flight and HTTP servers validate credentials (`FLIGHT_AUTH_MODE`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum AuthMode {
    /// Validate every credential (JWT, `sk_live_`, `pk_live_`) through the
    /// Python API's `POST /auth/introspect`, with a bounded local cache.
    /// The default (CAT-197).
    Introspection,
    /// Deprecated fallback, kept for one release: validate HS256 JWTs locally
    /// with `SUPABASE_JWT_SECRET` and resolve Shield groups through
    /// `GET /users/by-supabase-id/{id}/groups`. No API-key support.
    LocalJwt,
}

impl AuthMode {
    /// Parse a `FLIGHT_AUTH_MODE` value. Unknown values are an error, never a default.
    pub fn parse(value: &str) -> Result<Self> {
        match value.trim().to_ascii_lowercase().as_str() {
            "introspection" => Ok(Self::Introspection),
            "local_jwt" => Ok(Self::LocalJwt),
            other => anyhow::bail!(
                "Invalid FLIGHT_AUTH_MODE '{}': expected 'introspection' or 'local_jwt'",
                other
            ),
        }
    }
}

/// Upper bound on the introspection cache TTL: revocation latency is the TTL.
pub const MAX_INTROSPECTION_CACHE_TTL_SECONDS: u64 = 60;

#[derive(Debug, Clone, Deserialize)]
pub struct AuthConfig {
    /// Whether authentication is required
    pub enabled: bool,

    /// JWT secret for token validation (shared with Python API)
    pub jwt_secret: Option<String>,

    /// JWT audience to validate
    pub jwt_audience: String,

    /// Credential validation mode (`FLIGHT_AUTH_MODE`, default introspection)
    pub mode: AuthMode,

    /// Introspection endpoint (`INTROSPECTION_URL`, default `$PYTHON_API_URL/auth/introspect`)
    pub introspection_url: String,

    /// Positive-result cache TTL (`INTROSPECTION_CACHE_TTL_SECONDS`, 1..=60, default 30)
    pub introspection_cache_ttl_seconds: u64,

    /// Cache bound (`INTROSPECTION_CACHE_MAX_ENTRIES`, default 10000)
    pub introspection_cache_max_entries: usize,

    /// Per-call timeout (`INTROSPECTION_TIMEOUT_MS`, default 3000)
    pub introspection_timeout_ms: u64,

    /// Edge-attestation secret (`EDGE_PROXY_SECRET`). Traefik adds it as
    /// `X-Catalyst-Edge`; X-Forwarded-For is trusted only when it matches.
    #[serde(default)]
    pub edge_proxy_secret: Option<String>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct GroupConfig {
    /// Base URL for the Python API (used for group resolution)
    pub python_api_url: String,

    /// Cache TTL in seconds for resolved groups
    pub cache_ttl_seconds: u64,
}

impl Default for FlightConfig {
    fn default() -> Self {
        Self {
            host: "0.0.0.0".to_string(),
            port: 8816,
            max_message_size: 64 * 1024 * 1024, // 64MB
            batch_size: 10000,
        }
    }
}

impl Default for HttpConfig {
    fn default() -> Self {
        Self {
            host: "0.0.0.0".to_string(),
            port: 8817,
        }
    }
}

impl Default for CatalogConfig {
    fn default() -> Self {
        Self {
            rest_uri: "http://localhost:8000/v1/catalyst".to_string(),
            prefix: "catalyst".to_string(),
            timeout_seconds: 30,
        }
    }
}

impl Default for S3Config {
    fn default() -> Self {
        Self {
            endpoint: "http://localhost:9000".to_string(),
            region: "us-east-1".to_string(),
        }
    }
}

impl Default for AuthConfig {
    fn default() -> Self {
        Self {
            enabled: true,
            jwt_secret: None,
            jwt_audience: "authenticated".to_string(),
            mode: AuthMode::Introspection,
            introspection_url: "http://localhost:8000/auth/introspect".to_string(),
            introspection_cache_ttl_seconds: 30,
            introspection_cache_max_entries: 10_000,
            introspection_timeout_ms: 3_000,
            edge_proxy_secret: None,
        }
    }
}

impl Default for ShieldConfig {
    fn default() -> Self {
        Self {
            url: "http://localhost:8818".to_string(),
            enabled: false,
            fail_open: false,
        }
    }
}

impl Default for GroupConfig {
    fn default() -> Self {
        Self {
            python_api_url: "http://localhost:8000".to_string(),
            cache_ttl_seconds: 300,
        }
    }
}

impl Default for Config {
    fn default() -> Self {
        Self {
            flight: FlightConfig::default(),
            http: HttpConfig::default(),
            catalog: CatalogConfig::default(),
            s3: S3Config::default(),
            shield: ShieldConfig::default(),
            auth: AuthConfig::default(),
            groups: GroupConfig::default(),
        }
    }
}

impl Config {
    /// Load configuration from environment variables.
    pub fn from_env() -> Result<Self> {
        // Load .env file if present
        dotenvy::dotenv().ok();

        let config = Config {
            flight: FlightConfig {
                host: env::var("FLIGHT_RUST_HOST").unwrap_or_else(|_| "0.0.0.0".to_string()),
                port: env::var("FLIGHT_RUST_PORT")
                    .unwrap_or_else(|_| "8816".to_string())
                    .parse()
                    .context("Invalid FLIGHT_RUST_PORT")?,
                max_message_size: env::var("FLIGHT_MAX_MESSAGE_SIZE")
                    .unwrap_or_else(|_| (64 * 1024 * 1024).to_string())
                    .parse()
                    .context("Invalid FLIGHT_MAX_MESSAGE_SIZE")?,
                batch_size: env::var("FLIGHT_BATCH_SIZE")
                    .unwrap_or_else(|_| "10000".to_string())
                    .parse()
                    .context("Invalid FLIGHT_BATCH_SIZE")?,
            },
            http: HttpConfig {
                host: env::var("FLIGHT_RUST_HOST").unwrap_or_else(|_| "0.0.0.0".to_string()),
                port: env::var("FLIGHT_HTTP_PORT")
                    .unwrap_or_else(|_| "8817".to_string())
                    .parse()
                    .context("Invalid FLIGHT_HTTP_PORT")?,
            },
            catalog: CatalogConfig {
                rest_uri: env::var("ICEBERG_REST_URI")
                    .unwrap_or_else(|_| "http://localhost:8000/v1/catalyst".to_string()),
                prefix: env::var("ICEBERG_CATALOG_PREFIX")
                    .unwrap_or_else(|_| "catalyst".to_string()),
                timeout_seconds: env::var("ICEBERG_TIMEOUT_SECONDS")
                    .unwrap_or_else(|_| "30".to_string())
                    .parse()
                    .context("Invalid ICEBERG_TIMEOUT_SECONDS")?,
            },
            s3: S3Config {
                endpoint: env::var("S3_ENDPOINT")
                    .unwrap_or_else(|_| "http://localhost:9000".to_string()),
                region: env::var("S3_REGION").unwrap_or_else(|_| "us-east-1".to_string()),
            },
            shield: ShieldConfig {
                url: env::var("SHIELD_URL").unwrap_or_else(|_| "http://localhost:8818".to_string()),
                enabled: env::var("SHIELD_ENABLED")
                    .unwrap_or_else(|_| "false".to_string())
                    .parse()
                    .unwrap_or(false),
                fail_open: env::var("SHIELD_FAIL_OPEN")
                    .unwrap_or_else(|_| "false".to_string())
                    .parse()
                    .unwrap_or(false),
            },
            auth: AuthConfig {
                enabled: env::var("FLIGHT_REQUIRE_AUTH")
                    .unwrap_or_else(|_| "true".to_string())
                    .parse()
                    .unwrap_or(true),
                jwt_secret: env::var("SUPABASE_JWT_SECRET").ok(),
                jwt_audience: env::var("JWT_AUDIENCE")
                    .unwrap_or_else(|_| "authenticated".to_string()),
                mode: AuthMode::parse(
                    &env::var("FLIGHT_AUTH_MODE").unwrap_or_else(|_| "introspection".to_string()),
                )?,
                introspection_url: env::var("INTROSPECTION_URL").unwrap_or_else(|_| {
                    format!(
                        "{}/auth/introspect",
                        env::var("PYTHON_API_URL")
                            .unwrap_or_else(|_| "http://localhost:8000".to_string())
                            .trim_end_matches('/')
                    )
                }),
                introspection_cache_ttl_seconds: env::var("INTROSPECTION_CACHE_TTL_SECONDS")
                    .unwrap_or_else(|_| "30".to_string())
                    .parse()
                    .context("Invalid INTROSPECTION_CACHE_TTL_SECONDS")?,
                introspection_cache_max_entries: env::var("INTROSPECTION_CACHE_MAX_ENTRIES")
                    .unwrap_or_else(|_| "10000".to_string())
                    .parse()
                    .context("Invalid INTROSPECTION_CACHE_MAX_ENTRIES")?,
                introspection_timeout_ms: env::var("INTROSPECTION_TIMEOUT_MS")
                    .unwrap_or_else(|_| "3000".to_string())
                    .parse()
                    .context("Invalid INTROSPECTION_TIMEOUT_MS")?,
                edge_proxy_secret: env::var("EDGE_PROXY_SECRET").ok().filter(|s| !s.is_empty()),
            },
            groups: GroupConfig {
                python_api_url: env::var("PYTHON_API_URL")
                    .unwrap_or_else(|_| "http://localhost:8000".to_string()),
                cache_ttl_seconds: env::var("GROUP_CACHE_TTL_SECONDS")
                    .unwrap_or_else(|_| "300".to_string())
                    .parse()
                    .context("Invalid GROUP_CACHE_TTL_SECONDS")?,
            },
        };

        // Validate configuration
        config.validate()?;

        Ok(config)
    }

    /// Validate the configuration.
    fn validate(&self) -> Result<()> {
        if self.auth.enabled
            && self.auth.mode == AuthMode::LocalJwt
            && self.auth.jwt_secret.is_none()
        {
            anyhow::bail!(
                "FLIGHT_AUTH_MODE=local_jwt requires SUPABASE_JWT_SECRET. \
                 Set the secret, use FLIGHT_AUTH_MODE=introspection, or disable auth with FLIGHT_REQUIRE_AUTH=false"
            );
        }

        let ttl = self.auth.introspection_cache_ttl_seconds;
        if ttl == 0 || ttl > MAX_INTROSPECTION_CACHE_TTL_SECONDS {
            anyhow::bail!(
                "INTROSPECTION_CACHE_TTL_SECONDS must be 1..={} (it bounds revocation latency), got {}",
                MAX_INTROSPECTION_CACHE_TTL_SECONDS,
                ttl
            );
        }

        if self.auth.introspection_cache_max_entries == 0 {
            anyhow::bail!("INTROSPECTION_CACHE_MAX_ENTRIES must be at least 1");
        }

        if self.flight.port == 0 {
            anyhow::bail!("Flight port cannot be 0");
        }

        if self.http.port == 0 {
            anyhow::bail!("HTTP port cannot be 0");
        }

        if self.flight.port == self.http.port {
            anyhow::bail!("Flight and HTTP ports must be different");
        }

        Ok(())
    }

    /// Get the Flight server address string.
    pub fn flight_addr(&self) -> String {
        format!("{}:{}", self.flight.host, self.flight.port)
    }

    /// Get the HTTP server address string.
    pub fn http_addr(&self) -> String {
        format!("{}:{}", self.http.host, self.http.port)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_default_config() {
        let config = Config::default();
        assert_eq!(config.flight.port, 8816);
        assert_eq!(config.flight.host, "0.0.0.0");
        assert!(config.auth.enabled);
        assert_eq!(config.auth.mode, AuthMode::Introspection);
    }

    #[test]
    fn test_auth_mode_parse() {
        assert_eq!(
            AuthMode::parse("introspection").unwrap(),
            AuthMode::Introspection
        );
        assert_eq!(AuthMode::parse(" Local_JWT ").unwrap(), AuthMode::LocalJwt);
        assert!(AuthMode::parse("none").is_err());
        assert!(AuthMode::parse("").is_err());
    }

    #[test]
    fn test_introspection_mode_does_not_require_jwt_secret() {
        let config = Config::default();
        assert!(config.auth.jwt_secret.is_none());
        assert!(config.validate().is_ok());
    }

    #[test]
    fn test_local_jwt_mode_requires_jwt_secret() {
        let mut config = Config::default();
        config.auth.mode = AuthMode::LocalJwt;
        assert!(config.validate().is_err());
        config.auth.jwt_secret = Some("x".repeat(32));
        assert!(config.validate().is_ok());
    }

    #[test]
    fn test_introspection_ttl_bounded() {
        let mut config = Config::default();
        config.auth.introspection_cache_ttl_seconds = 0;
        assert!(config.validate().is_err());
        config.auth.introspection_cache_ttl_seconds = 61;
        assert!(config.validate().is_err());
        config.auth.introspection_cache_ttl_seconds = 60;
        assert!(config.validate().is_ok());
    }
}

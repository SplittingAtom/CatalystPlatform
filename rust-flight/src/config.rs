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

#[derive(Debug, Clone, Deserialize)]
pub struct AuthConfig {
    /// Whether authentication is required
    pub enabled: bool,

    /// JWT secret for token validation (shared with Python API)
    pub jwt_secret: Option<String>,

    /// JWT audience to validate
    pub jwt_audience: String,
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
                url: env::var("SHIELD_URL")
                    .unwrap_or_else(|_| "http://localhost:8818".to_string()),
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
        if self.auth.enabled && self.auth.jwt_secret.is_none() {
            anyhow::bail!(
                "Authentication is enabled but SUPABASE_JWT_SECRET is not set. \
                 Either set the secret or disable auth with FLIGHT_REQUIRE_AUTH=false"
            );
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
    }
}

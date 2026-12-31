//! Iceberg REST Catalog client implementation.
//!
//! This client fetches table metadata from the Python API's Iceberg REST Catalog
//! endpoints, including S3 credentials needed to read Parquet files directly.

use anyhow::{Context, Result};
use reqwest::Client;
use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::sync::Arc;
use std::time::Duration;
use tracing::{debug, info, warn};

use crate::config::CatalogConfig;

/// Client for the Iceberg REST Catalog API.
#[derive(Clone)]
pub struct RestCatalogClient {
    /// HTTP client
    client: Client,

    /// Base URI for the REST API
    base_uri: String,

    /// Catalog prefix
    prefix: String,

    /// Request timeout
    timeout: Duration,

    /// Service auth token (for internal requests)
    service_token: Option<String>,
}

/// Table metadata response from the REST API.
#[derive(Debug, Clone, Deserialize)]
pub struct LoadTableResponse {
    /// Path to the metadata JSON file
    #[serde(rename = "metadata-location")]
    pub metadata_location: String,

    /// Full table metadata
    pub metadata: TableMetadata,

    /// S3 configuration including credentials
    #[serde(default)]
    pub config: HashMap<String, String>,
}

/// Simplified table metadata (we extract what we need).
#[derive(Debug, Clone, Deserialize)]
pub struct TableMetadata {
    /// Table format version
    #[serde(rename = "format-version")]
    pub format_version: i32,

    /// Table UUID
    #[serde(rename = "table-uuid")]
    pub table_uuid: String,

    /// Table location (S3 path)
    pub location: String,

    /// Last updated timestamp
    #[serde(rename = "last-updated-ms")]
    pub last_updated_ms: i64,

    /// Current schema ID
    #[serde(rename = "current-schema-id")]
    pub current_schema_id: i32,

    /// Table schemas
    pub schemas: Vec<TableSchema>,

    /// Partition specs
    #[serde(rename = "partition-specs")]
    pub partition_specs: Vec<PartitionSpec>,

    /// Current snapshot ID (may be null for empty tables)
    #[serde(rename = "current-snapshot-id")]
    pub current_snapshot_id: Option<i64>,

    /// Table properties
    #[serde(default)]
    pub properties: HashMap<String, String>,
}

/// Table schema from metadata.
#[derive(Debug, Clone, Deserialize)]
pub struct TableSchema {
    #[serde(rename = "schema-id")]
    pub schema_id: i32,

    pub fields: Vec<SchemaField>,
}

/// Schema field definition.
#[derive(Debug, Clone, Deserialize)]
pub struct SchemaField {
    pub id: i32,
    pub name: String,
    pub required: bool,
    #[serde(rename = "type")]
    pub field_type: serde_json::Value, // Can be string or complex type
    pub doc: Option<String>,
}

/// Partition specification.
#[derive(Debug, Clone, Deserialize)]
pub struct PartitionSpec {
    #[serde(rename = "spec-id")]
    pub spec_id: i32,
    pub fields: Vec<PartitionField>,
}

/// Partition field definition.
#[derive(Debug, Clone, Deserialize)]
pub struct PartitionField {
    #[serde(rename = "field-id")]
    pub field_id: i32,
    #[serde(rename = "source-id")]
    pub source_id: i32,
    pub name: String,
    pub transform: String,
}

/// S3 credentials extracted from table config.
#[derive(Debug, Clone)]
pub struct S3Credentials {
    pub endpoint: String,
    pub region: String,
    pub access_key_id: String,
    pub secret_access_key: String,
}

/// List namespaces response.
#[derive(Debug, Clone, Deserialize)]
pub struct ListNamespacesResponse {
    pub namespaces: Vec<Vec<String>>,
}

/// List tables response.
#[derive(Debug, Clone, Deserialize)]
pub struct ListTablesResponse {
    pub identifiers: Vec<TableIdentifier>,
}

/// Table identifier from list response.
#[derive(Debug, Clone, Deserialize)]
pub struct TableIdentifier {
    pub namespace: Vec<String>,
    pub name: String,
}

/// Why the catalog did not confirm a commit.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum CommitFailure {
    /// 409: another writer got there first. Nothing was applied.
    Conflict(String),
    /// 401/403: the caller may not write this table. Nothing was applied.
    Denied(String),
    /// Any other definite refusal. Nothing was applied.
    Rejected(String),
    /// No definite answer (timeout, connection lost, server error): the commit
    /// may have been applied.
    Unknown(String),
}

/// A commit waits longer than a read: giving up early leaves its outcome unknown.
const COMMIT_TIMEOUT: Duration = Duration::from_secs(90);

/// The message of an Iceberg REST error body, capped.
fn error_message(body: &str) -> String {
    let parsed: Option<serde_json::Value> = serde_json::from_str(body).ok();
    let message = parsed.as_ref().and_then(|v| {
        ["/detail/error/message", "/error/message", "/detail"]
            .iter()
            .find_map(|path| v.pointer(path)?.as_str())
    });
    message.unwrap_or("no details").chars().take(500).collect()
}

fn commit_failure(status: u16, body: &str) -> CommitFailure {
    let message = error_message(body);
    match status {
        409 => CommitFailure::Conflict(message),
        401 | 403 => CommitFailure::Denied(message),
        // The catalog also answers 400 when writing the new metadata or updating
        // its database failed, and the database may have been updated by then.
        400 if message.contains("Commit failed") => CommitFailure::Unknown(message),
        400..=499 => CommitFailure::Rejected(message),
        _ => CommitFailure::Unknown(format!("HTTP {status}: {message}")),
    }
}

impl RestCatalogClient {
    /// Create a new REST catalog client.
    pub fn new(config: &CatalogConfig) -> Result<Self> {
        let client = Client::builder()
            .timeout(Duration::from_secs(config.timeout_seconds))
            .build()
            .context("Failed to create HTTP client")?;

        // Parse the REST URI to extract base and prefix
        // Expected format: http://host:port/v1/prefix
        let base_uri = config.rest_uri.trim_end_matches('/').to_string();

        Ok(Self {
            client,
            base_uri,
            prefix: config.prefix.clone(),
            timeout: Duration::from_secs(config.timeout_seconds),
            service_token: None,
        })
    }

    /// Build the client from config plus `ICEBERG_SERVICE_TOKEN`.
    ///
    /// When the env var holds a service-account key (sk_live_), every catalog
    /// request authenticates as that service identity and the caller's
    /// credential is never forwarded (CAT-217 option b): callers then need no
    /// catalog or storage rights of their own, and Shield still evaluates the
    /// caller. Unset/empty keeps the legacy behavior (forward the caller).
    pub fn from_config_and_env(config: &CatalogConfig) -> Result<Self> {
        match std::env::var("ICEBERG_SERVICE_TOKEN") {
            Ok(t) if !t.trim().is_empty() => {
                tracing::info!("Iceberg catalog: loading tables with the service identity");
                Self::with_token(config, t.trim().to_string())
            }
            _ => Self::new(config),
        }
    }

    /// Create a new REST catalog client with a service token for authentication.
    pub fn with_token(config: &CatalogConfig, token: String) -> Result<Self> {
        let mut client = Self::new(config)?;
        client.service_token = Some(token);
        Ok(client)
    }

    /// Set the authentication token for subsequent requests.
    pub fn set_token(&mut self, token: Option<String>) {
        self.service_token = token;
    }

    /// Build a request with optional authentication.
    fn build_request(&self, method: reqwest::Method, url: &str) -> reqwest::RequestBuilder {
        self.build_request_with_token(method, url, None)
    }

    /// Build a request authenticated as the service identity when one is
    /// configured, otherwise as the caller (`token`).
    fn build_request_with_token(
        &self,
        method: reqwest::Method,
        url: &str,
        token: Option<&str>,
    ) -> reqwest::RequestBuilder {
        let mut request = self.client.request(method, url);
        let auth_token = self
            .service_token
            .clone()
            .or_else(|| token.map(String::from));
        if let Some(t) = auth_token {
            request = request.header("Authorization", format!("Bearer {}", t));
        }
        request
    }

    /// Load table metadata including S3 credentials.
    ///
    /// This is the CRITICAL method for query execution - it fetches the table
    /// metadata and S3 credentials needed to read Parquet files.
    pub async fn load_table(&self, namespace: &str, table: &str) -> Result<LoadTableResponse> {
        self.load_table_with_token(namespace, table, None).await
    }

    /// Load table metadata with explicit authentication token.
    ///
    /// Uses `?snapshots=refs` to request only referenced snapshots,
    /// reducing payload size since we only need metadata.location and config.
    pub async fn load_table_with_token(
        &self,
        namespace: &str,
        table: &str,
        token: Option<&str>,
    ) -> Result<LoadTableResponse> {
        let url = format!(
            "{}/namespaces/{}/tables/{}?snapshots=refs",
            self.base_uri, namespace, table
        );

        debug!("Loading table from REST API: {}", url);

        let response = self
            .build_request_with_token(reqwest::Method::GET, &url, token)
            .send()
            .await
            .context("Failed to send request to REST catalog")?;

        if !response.status().is_success() {
            let status = response.status();
            let body = response.text().await.unwrap_or_default();
            anyhow::bail!(
                "Failed to load table {}.{}: {} - {}",
                namespace,
                table,
                status,
                body
            );
        }

        let table_response: LoadTableResponse = response
            .json()
            .await
            .context("Failed to parse table response")?;

        info!(
            "Loaded table {}.{} from {} with {} config keys",
            namespace,
            table,
            table_response.metadata.location,
            table_response.config.len()
        );

        Ok(table_response)
    }

    /// Commit table updates as the CALLER.
    ///
    /// Never uses the service identity, whatever is configured: that would let
    /// anyone this server talks to write with the server's rights.
    pub async fn commit_table_as_caller(
        &self,
        namespace: &str,
        table: &str,
        caller_token: Option<&str>,
        body: &serde_json::Value,
    ) -> std::result::Result<(), CommitFailure> {
        let url = format!(
            "{}/namespaces/{}/tables/{}",
            self.base_uri, namespace, table
        );
        let mut request = self.client.post(&url).timeout(COMMIT_TIMEOUT).json(body);
        if let Some(token) = caller_token {
            request = request.header("Authorization", format!("Bearer {token}"));
        }
        let response = match request.send().await {
            Ok(r) => r,
            Err(e) if e.is_connect() => {
                return Err(CommitFailure::Rejected(
                    "cannot reach the catalog".to_string(),
                ))
            }
            Err(_) => {
                return Err(CommitFailure::Unknown(
                    "no answer from the catalog".to_string(),
                ))
            }
        };
        let status = response.status();
        if status.is_success() {
            return Ok(());
        }
        Err(commit_failure(
            status.as_u16(),
            &response.text().await.unwrap_or_default(),
        ))
    }

    /// Extract S3 credentials from table config.
    pub fn extract_s3_credentials(config: &HashMap<String, String>) -> Option<S3Credentials> {
        let endpoint = config.get("s3.endpoint").cloned()?;
        let region = config
            .get("s3.region")
            .cloned()
            .unwrap_or_else(|| "us-east-1".to_string());
        let access_key_id = config.get("s3.access-key-id").cloned()?;
        let secret_access_key = config.get("s3.secret-access-key").cloned()?;

        Some(S3Credentials {
            endpoint,
            region,
            access_key_id,
            secret_access_key,
        })
    }

    /// List all namespaces.
    pub async fn list_namespaces(&self) -> Result<Vec<Vec<String>>> {
        self.list_namespaces_with_token(None).await
    }

    /// List all namespaces with explicit authentication token.
    pub async fn list_namespaces_with_token(
        &self,
        token: Option<&str>,
    ) -> Result<Vec<Vec<String>>> {
        let url = format!("{}/namespaces", self.base_uri);

        let response = self
            .build_request_with_token(reqwest::Method::GET, &url, token)
            .send()
            .await
            .context("Failed to list namespaces")?;

        if !response.status().is_success() {
            let status = response.status();
            let body = response.text().await.unwrap_or_default();
            anyhow::bail!("Failed to list namespaces: {} - {}", status, body);
        }

        let ns_response: ListNamespacesResponse = response.json().await?;
        Ok(ns_response.namespaces)
    }

    /// List tables in a namespace.
    pub async fn list_tables(&self, namespace: &str) -> Result<Vec<String>> {
        self.list_tables_with_token(namespace, None).await
    }

    /// List tables in a namespace with explicit authentication token.
    pub async fn list_tables_with_token(
        &self,
        namespace: &str,
        token: Option<&str>,
    ) -> Result<Vec<String>> {
        let url = format!("{}/namespaces/{}/tables", self.base_uri, namespace);

        let response = self
            .build_request_with_token(reqwest::Method::GET, &url, token)
            .send()
            .await
            .context("Failed to list tables")?;

        if !response.status().is_success() {
            let status = response.status();
            let body = response.text().await.unwrap_or_default();
            anyhow::bail!(
                "Failed to list tables in {}: {} - {}",
                namespace,
                status,
                body
            );
        }

        let tables_response: ListTablesResponse = response.json().await?;
        Ok(tables_response
            .identifiers
            .into_iter()
            .map(|t| t.name)
            .collect())
    }

    /// Check if a table exists.
    pub async fn table_exists(&self, namespace: &str, table: &str) -> Result<bool> {
        let url = format!(
            "{}/namespaces/{}/tables/{}",
            self.base_uri, namespace, table
        );

        let response = self
            .build_request(reqwest::Method::HEAD, &url)
            .send()
            .await?;

        Ok(response.status().is_success())
    }

    /// Parse a full table identifier (catalog.namespace.table) into components.
    pub fn parse_table_identifier(identifier: &str) -> Result<(String, String)> {
        let parts: Vec<&str> = identifier.split('.').collect();

        match parts.len() {
            3 => {
                // catalog.namespace.table -> namespace = "catalog.namespace"
                let namespace = format!("{}.{}", parts[0], parts[1]);
                let table = parts[2].to_string();
                Ok((namespace, table))
            }
            2 => {
                // namespace.table (no catalog)
                let namespace = parts[0].to_string();
                let table = parts[1].to_string();
                Ok((namespace, table))
            }
            _ => anyhow::bail!(
                "Invalid table identifier '{}': expected format 'catalog.namespace.table' or 'namespace.table'",
                identifier
            ),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_a_definite_refusal_counts_as_not_committed() {
        let body = |m: &str| serde_json::json!({"detail": {"error": {"message": m}}}).to_string();
        assert_eq!(
            commit_failure(409, &body("c")),
            CommitFailure::Conflict("c".into())
        );
        assert_eq!(
            commit_failure(403, &body("d")),
            CommitFailure::Denied("d".into())
        );
        assert_eq!(
            commit_failure(400, &body("bad")),
            CommitFailure::Rejected("bad".into())
        );
        assert!(matches!(
            commit_failure(400, &body("Commit failed: x")),
            CommitFailure::Unknown(_)
        ));
        assert!(matches!(
            commit_failure(502, "<html>"),
            CommitFailure::Unknown(_)
        ));
    }

    #[tokio::test]
    async fn a_commit_carries_the_caller_never_the_service_identity() {
        use axum::{http::HeaderMap, routing::post, Router};
        let seen = Arc::new(std::sync::Mutex::new(vec![]));
        let record = seen.clone();
        let app = Router::new().route(
            "/namespaces/{ns}/tables/{t}",
            post(move |headers: HeaderMap| async move {
                let auth = headers
                    .get("authorization")
                    .map(|v| v.to_str().unwrap().to_string());
                record.lock().unwrap().push(auth);
            }),
        );
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let rest_uri = format!("http://{}", listener.local_addr().unwrap());
        tokio::spawn(async move { axum::serve(listener, app).await.unwrap() });
        let config = CatalogConfig {
            rest_uri,
            ..Default::default()
        };
        let client = RestCatalogClient::with_token(&config, "service".into()).unwrap();
        let body = serde_json::json!({});
        client
            .commit_table_as_caller("a.b", "t", Some("caller"), &body)
            .await
            .unwrap();
        client
            .commit_table_as_caller("a.b", "t", None, &body)
            .await
            .unwrap();
        assert_eq!(
            *seen.lock().unwrap(),
            vec![Some("Bearer caller".to_string()), None]
        );
    }

    #[test]
    fn test_parse_table_identifier() {
        // Three-part identifier
        let (ns, table) =
            RestCatalogClient::parse_table_identifier("baseball.mlb.batting").unwrap();
        assert_eq!(ns, "baseball.mlb");
        assert_eq!(table, "batting");

        // Two-part identifier
        let (ns, table) = RestCatalogClient::parse_table_identifier("mlb.batting").unwrap();
        assert_eq!(ns, "mlb");
        assert_eq!(table, "batting");

        // Invalid identifiers
        assert!(RestCatalogClient::parse_table_identifier("batting").is_err());
        assert!(RestCatalogClient::parse_table_identifier("a.b.c.d").is_err());
    }

    #[test]
    fn test_extract_s3_credentials() {
        let mut config = HashMap::new();
        config.insert("s3.endpoint".to_string(), "http://minio:9000".to_string());
        config.insert("s3.region".to_string(), "us-east-1".to_string());
        config.insert("s3.access-key-id".to_string(), "minioadmin".to_string());
        config.insert("s3.secret-access-key".to_string(), "minioadmin".to_string());

        let creds = RestCatalogClient::extract_s3_credentials(&config).unwrap();
        assert_eq!(creds.endpoint, "http://minio:9000");
        assert_eq!(creds.access_key_id, "minioadmin");
    }

    #[test]
    fn test_missing_credentials() {
        let config = HashMap::new();
        assert!(RestCatalogClient::extract_s3_credentials(&config).is_none());
    }
}

#[cfg(test)]
mod service_identity_tests {
    use super::RestCatalogClient;
    use crate::config::CatalogConfig;

    fn cfg() -> CatalogConfig {
        CatalogConfig {
            rest_uri: "http://api:8000/v1/catalyst".into(),
            prefix: "catalyst".into(),
            timeout_seconds: 5,
        }
    }

    fn auth_header(c: &RestCatalogClient, caller: Option<&str>) -> Option<String> {
        let req = c
            .build_request_with_token(reqwest::Method::GET, "http://api:8000/x", caller)
            .build()
            .unwrap();
        req.headers()
            .get("Authorization")
            .map(|v| v.to_str().unwrap().to_string())
    }

    #[test]
    fn service_identity_replaces_the_caller_credential() {
        let c = RestCatalogClient::with_token(&cfg(), "sk_live_service".into()).unwrap();
        assert_eq!(
            auth_header(&c, Some("pk_live_caller")).as_deref(),
            Some("Bearer sk_live_service")
        );
        assert_eq!(
            auth_header(&c, None).as_deref(),
            Some("Bearer sk_live_service")
        );
    }

    #[test]
    fn without_service_identity_the_caller_is_forwarded() {
        let c = RestCatalogClient::new(&cfg()).unwrap();
        assert_eq!(
            auth_header(&c, Some("a.jwt.token")).as_deref(),
            Some("Bearer a.jwt.token")
        );
        assert_eq!(auth_header(&c, None), None);
    }
}

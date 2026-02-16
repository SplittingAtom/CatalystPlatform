//! SQL query executor using DataFusion.
//!
//! This module executes SQL queries using Apache DataFusion, loading table
//! data directly from S3 using credentials provided by the REST Catalog.

use anyhow::{Context, Result};
use arrow::record_batch::RecordBatch;
use datafusion::prelude::*;
use datafusion::execution::context::SessionContext;
use datafusion::datasource::listing::ListingOptions;
use object_store::aws::AmazonS3Builder;
use std::collections::HashMap;
use std::sync::Arc;
use tracing::{debug, info, warn};
use url::Url;

use crate::catalog::{RestCatalogClient, rest::S3Credentials};
use crate::config::Config;
use crate::policy::ShieldClient;
use crate::policy::models::{MaskingDirective, RowFilterDirective};
use crate::policy::row_filter::apply_row_filters;
use crate::storage::S3StorageConfig;

/// SQL query executor using DataFusion.
pub struct QueryExecutor {
    /// DataFusion session context
    ctx: SessionContext,

    /// REST catalog client
    catalog_client: Arc<RestCatalogClient>,

    /// Shield policy client
    shield_client: Option<Arc<ShieldClient>>,

    /// Registered tables (table_id -> registered)
    registered_tables: HashMap<String, bool>,

    /// Server configuration
    config: Config,
}

impl QueryExecutor {
    /// Create a new query executor.
    pub fn new(catalog_client: Arc<RestCatalogClient>, config: &Config) -> Result<Self> {
        // Create DataFusion session with default config
        let session_config = SessionConfig::new()
            .with_information_schema(true)
            .with_default_catalog_and_schema("catalyst", "public");

        let ctx = SessionContext::new_with_config(session_config);

        Ok(Self {
            ctx,
            catalog_client,
            shield_client: None,
            registered_tables: HashMap::new(),
            config: config.clone(),
        })
    }

    /// Set the Shield client for data policy evaluation.
    pub fn set_shield_client(&mut self, client: Arc<ShieldClient>) {
        self.shield_client = Some(client);
    }

    /// Execute a SQL query and return results as Arrow RecordBatches.
    /// Masking directives are discarded for callers that don't need them.
    pub async fn execute_sql(&mut self, sql: &str) -> Result<Vec<RecordBatch>> {
        let (batches, _directives) = self.execute_sql_with_token(sql, None).await?;
        Ok(batches)
    }

    /// Execute a SQL query with explicit authentication token.
    /// Returns both the result batches and any masking directives from Shield.
    pub async fn execute_sql_with_token(&mut self, sql: &str, token: Option<&str>) -> Result<(Vec<RecordBatch>, Vec<MaskingDirective>)> {
        info!("Executing SQL: {}", sql);

        // Extract table references from the SQL
        let table_refs = self.extract_table_references(sql);
        debug!("Found table references: {:?}", table_refs);

        // Check data policies via Shield (if enabled) and collect masking/row-filter directives.
        let mut masking_directives: Vec<MaskingDirective> = Vec::new();
        let mut row_filter_directives: Vec<RowFilterDirective> = Vec::new();
        if let Some(ref shield) = self.shield_client {
            if shield.is_enabled() && !table_refs.is_empty() {
                // Extract user context from JWT token if available
                let (user_id, user_groups, is_super_admin) =
                    Self::extract_user_context(token, &self.config);

                if let Some(uid) = user_id {
                    let (results, masking, row_filters) = shield
                        .evaluate_with_masking(
                            &uid,
                            &user_groups,
                            is_super_admin,
                            &table_refs,
                        )
                        .await?;

                    // Check for denied tables.
                    let denied: Vec<&crate::policy::models::EvalResult> =
                        results.iter().filter(|r| !r.allowed).collect();
                    if !denied.is_empty() {
                        let denied_tables: Vec<&str> =
                            denied.iter().map(|r| r.table.as_str()).collect();
                        let reasons: Vec<String> = denied
                            .iter()
                            .map(|r| {
                                r.denial_reason
                                    .clone()
                                    .unwrap_or_else(|| format!("Access denied to {}", r.table))
                            })
                            .collect();
                        anyhow::bail!(
                            "Access denied to table(s): {}. {}",
                            denied_tables.join(", "),
                            reasons.join("; ")
                        );
                    }

                    masking_directives = masking;
                    row_filter_directives = row_filters;
                }
            }
        }

        // Apply row filters PRE-query (inject WHERE clauses).
        let effective_sql = if row_filter_directives.is_empty() {
            sql.to_string()
        } else {
            let filtered = apply_row_filters(sql, &row_filter_directives);
            debug!("Row-filtered SQL: {}", filtered);
            filtered
        };

        // Transform SQL to use safe table names (dots -> underscores)
        let mut transformed_sql = effective_sql;
        for table_ref in &table_refs {
            let safe_name = table_ref.replace('.', "_");
            // Replace the table reference with the safe name in SQL
            // Handle both quoted and unquoted forms
            transformed_sql = transformed_sql.replace(&format!("\"{}\"", table_ref), &safe_name);
            transformed_sql = transformed_sql.replace(table_ref, &safe_name);
        }
        debug!("Transformed SQL: {}", transformed_sql);

        // Register each referenced table if not already registered
        for table_ref in &table_refs {
            if !self.registered_tables.contains_key(table_ref) {
                if let Err(e) = self.register_table_with_token(table_ref, token).await {
                    warn!("Failed to register table {}: {}", table_ref, e);
                    // Continue - table might not exist or query might not actually need it
                }
            }
        }

        // Execute the transformed query
        let df = self.ctx.sql(&transformed_sql).await.context("Failed to parse SQL")?;

        // Collect results
        let batches = df.collect().await.context("Failed to execute query")?;

        info!("Query returned {} batches", batches.len());
        Ok((batches, masking_directives))
    }

    /// Register a table with DataFusion using REST Catalog metadata.
    async fn register_table(&mut self, table_id: &str) -> Result<()> {
        self.register_table_with_token(table_id, None).await
    }

    /// Register a table with explicit authentication token.
    async fn register_table_with_token(&mut self, table_id: &str, token: Option<&str>) -> Result<()> {
        debug!("Registering table: {}", table_id);

        // Parse table identifier
        let (namespace, table_name) =
            RestCatalogClient::parse_table_identifier(table_id)
                .context("Invalid table identifier")?;

        // Load table metadata from REST catalog
        let table_response = self
            .catalog_client
            .load_table_with_token(&namespace, &table_name, token)
            .await
            .context("Failed to load table from catalog")?;

        // Extract S3 credentials
        let creds = RestCatalogClient::extract_s3_credentials(&table_response.config)
            .ok_or_else(|| anyhow::anyhow!("No S3 credentials in table config"))?;

        // Get table location
        let table_location = &table_response.metadata.location;

        // Register the table as a Parquet data source
        // Note: For full Iceberg support, we would use iceberg-datafusion here.
        // This simplified implementation reads Parquet files directly.
        self.register_parquet_table(table_id, table_location, &creds)
            .await?;

        self.registered_tables.insert(table_id.to_string(), true);
        info!("Registered table: {}", table_id);

        Ok(())
    }

    /// Register a Parquet table from S3.
    async fn register_parquet_table(
        &self,
        table_id: &str,
        table_location: &str,
        creds: &S3Credentials,
    ) -> Result<()> {
        // Build the data path (Iceberg tables store data in /data directory)
        let data_path = format!("{}/data/", table_location);

        debug!(
            "Registering Parquet table {} from {} with endpoint {}",
            table_id, data_path, creds.endpoint
        );

        // Parse the S3 URL to get bucket name
        let url = Url::parse(&data_path).context("Invalid S3 URL")?;
        let bucket = url.host_str().ok_or_else(|| anyhow::anyhow!("No bucket in S3 URL"))?;

        // Build S3 object store with credentials
        // Note: MinIO requires path-style access (virtual_hosted_style_request = false)
        let s3_store = AmazonS3Builder::new()
            .with_bucket_name(bucket)
            .with_region(&creds.region)
            .with_access_key_id(&creds.access_key_id)
            .with_secret_access_key(&creds.secret_access_key)
            .with_endpoint(&creds.endpoint)
            .with_allow_http(true)
            .with_virtual_hosted_style_request(false)  // Required for MinIO
            .build()
            .context("Failed to build S3 object store")?;

        // Register the object store with the session context
        let s3_url = Url::parse(&format!("s3://{}/", bucket)).context("Invalid bucket URL")?;
        self.ctx.runtime_env().register_object_store(&s3_url, Arc::new(s3_store));

        info!("Registered S3 object store for bucket: {}", bucket);

        // Create listing table options for Parquet files
        let listing_options = ListingOptions::new(Arc::new(
            datafusion::datasource::file_format::parquet::ParquetFormat::default(),
        ))
        .with_file_extension(".parquet");

        // DataFusion interprets dots as schema separators, so replace with underscores
        // for internal table naming. We'll map back when querying.
        let safe_table_id = table_id.replace('.', "_");

        // Register the table
        // Note: This is a simplified approach. For production, we would:
        // 1. Use iceberg-datafusion to read the actual Iceberg manifest
        // 2. Handle schema evolution properly
        // 3. Support time travel queries
        self.ctx
            .register_listing_table(&safe_table_id, &data_path, listing_options, None, None)
            .await
            .context("Failed to register listing table")?;

        info!("Registered table {} as {} from {}", table_id, safe_table_id, data_path);

        Ok(())
    }

    /// Extract table references from SQL.
    ///
    /// This is a simplified parser. For production, use sqlparser-rs.
    fn extract_table_references(&self, sql: &str) -> Vec<String> {
        let mut tables = Vec::new();
        let sql_upper = sql.to_uppercase();

        // Look for FROM and JOIN clauses
        let keywords = ["FROM ", "JOIN "];

        for keyword in keywords {
            let mut search_from = 0;
            while let Some(pos) = sql_upper[search_from..].find(keyword) {
                let abs_pos = search_from + pos + keyword.len();
                let remaining = &sql[abs_pos..];
                let remaining_trimmed = remaining.trim_start();

                // Skip if this is a subquery
                if remaining_trimmed.starts_with('(') {
                    search_from = abs_pos;
                    continue;
                }

                // Extract table name (until whitespace, comma, or special char)
                let end_pos = remaining_trimmed
                    .find(|c: char| {
                        c.is_whitespace() || c == ',' || c == ')' || c == ';' || c == '('
                    })
                    .unwrap_or(remaining_trimmed.len());

                if end_pos > 0 {
                    let table_name = &remaining_trimmed[..end_pos];
                    // Skip SQL keywords
                    if !["WHERE", "ON", "AND", "OR", "GROUP", "ORDER", "LIMIT", "HAVING"]
                        .contains(&table_name.to_uppercase().as_str())
                    {
                        tables.push(table_name.to_string());
                    }
                }

                search_from = abs_pos;
            }
        }

        // Remove duplicates
        tables.sort();
        tables.dedup();
        tables
    }

    /// Extract user context from a JWT token for policy evaluation.
    fn extract_user_context(
        token: Option<&str>,
        config: &Config,
    ) -> (Option<String>, Vec<String>, bool) {
        let Some(token) = token else {
            return (None, vec![], false);
        };

        let Some(ref secret) = config.auth.jwt_secret else {
            return (None, vec![], false);
        };

        // Decode JWT to extract user claims (sub, role)
        use jsonwebtoken::{decode, DecodingKey, Validation, Algorithm};

        let mut validation = Validation::new(Algorithm::HS256);
        validation.set_audience(&[&config.auth.jwt_audience]);
        // Be lenient - allow missing audience
        validation.validate_aud = false;

        #[derive(serde::Deserialize)]
        struct Claims {
            sub: Option<String>,
            role: Option<String>,
            user_metadata: Option<UserMetadata>,
        }

        #[derive(serde::Deserialize)]
        struct UserMetadata {
            is_super_admin: Option<bool>,
        }

        match decode::<Claims>(token, &DecodingKey::from_secret(secret.as_bytes()), &validation) {
            Ok(data) => {
                let user_id = data.claims.sub;
                let is_super_admin = data
                    .claims
                    .user_metadata
                    .and_then(|m| m.is_super_admin)
                    .unwrap_or(false);
                // Groups would need to be resolved from the database;
                // for now pass empty and let Shield handle it.
                // NOTE: Group-based masking policies are not enforced
                // in the Rust Flight server until group resolution is
                // implemented here or delegated to Shield.
                if user_id.is_some() {
                    warn!("User group resolution not implemented in Rust Flight — group-based masking policies will not be enforced via this path");
                }
                (user_id, vec![], is_super_admin)
            }
            Err(e) => {
                warn!("Failed to decode JWT for policy check: {}", e);
                (None, vec![], false)
            }
        }
    }

    /// Get the DataFusion session context.
    pub fn context(&self) -> &SessionContext {
        &self.ctx
    }

    /// Clear registered tables (useful for testing).
    pub fn clear_tables(&mut self) {
        self.registered_tables.clear();
        // Note: DataFusion doesn't have a direct way to unregister tables
        // In production, we might create a new SessionContext instead
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_extract_table_references() {
        let config = Config::default();
        let catalog = Arc::new(RestCatalogClient::new(&config.catalog).unwrap());
        let executor = QueryExecutor::new(catalog, &config).unwrap();

        // Simple SELECT
        let tables = executor.extract_table_references("SELECT * FROM baseball.mlb.batting");
        assert!(tables.contains(&"baseball.mlb.batting".to_string()));

        // With JOIN
        let tables = executor.extract_table_references(
            "SELECT a.* FROM baseball.mlb.batting a JOIN baseball.mlb.players b ON a.id = b.id",
        );
        assert!(tables.contains(&"baseball.mlb.batting".to_string()));
        assert!(tables.contains(&"baseball.mlb.players".to_string()));

        // With WHERE clause
        let tables = executor.extract_table_references(
            "SELECT * FROM mydb.myns.mytable WHERE x > 10",
        );
        assert!(tables.contains(&"mydb.myns.mytable".to_string()));
        assert!(!tables.contains(&"WHERE".to_string()));
    }
}

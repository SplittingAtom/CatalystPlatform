//! SQL query executor using DataFusion.
//!
//! This module executes SQL queries using Apache DataFusion, loading table
//! data directly from S3 using credentials provided by the REST Catalog.

use anyhow::{Context, Result};
use arrow::record_batch::RecordBatch;
use datafusion::prelude::*;
use datafusion::execution::context::SessionContext;
use std::collections::HashMap;
use std::sync::Arc;
use tracing::{debug, info, warn};

use crate::catalog::{RestCatalogClient, rest::S3Credentials};
use crate::config::Config;
use crate::storage::S3StorageConfig;

/// SQL query executor using DataFusion.
pub struct QueryExecutor {
    /// DataFusion session context
    ctx: SessionContext,

    /// REST catalog client
    catalog_client: Arc<RestCatalogClient>,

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
            registered_tables: HashMap::new(),
            config: config.clone(),
        })
    }

    /// Execute a SQL query and return results as Arrow RecordBatches.
    pub async fn execute_sql(&mut self, sql: &str) -> Result<Vec<RecordBatch>> {
        info!("Executing SQL: {}", sql);

        // Extract table references from the SQL
        let table_refs = self.extract_table_references(sql);
        debug!("Found table references: {:?}", table_refs);

        // Register each referenced table if not already registered
        for table_ref in &table_refs {
            if !self.registered_tables.contains_key(table_ref) {
                if let Err(e) = self.register_table(table_ref).await {
                    warn!("Failed to register table {}: {}", table_ref, e);
                    // Continue - table might not exist or query might not actually need it
                }
            }
        }

        // Execute the query
        let df = self.ctx.sql(sql).await.context("Failed to parse SQL")?;

        // Collect results
        let batches = df.collect().await.context("Failed to execute query")?;

        info!("Query returned {} batches", batches.len());
        Ok(batches)
    }

    /// Register a table with DataFusion using REST Catalog metadata.
    async fn register_table(&mut self, table_id: &str) -> Result<()> {
        debug!("Registering table: {}", table_id);

        // Parse table identifier
        let (namespace, table_name) =
            RestCatalogClient::parse_table_identifier(table_id)
                .context("Invalid table identifier")?;

        // Load table metadata from REST catalog
        let table_response = self
            .catalog_client
            .load_table(&namespace, &table_name)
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
            "Registering Parquet table {} from {}",
            table_id, data_path
        );

        // Configure S3 options for object_store
        let mut options = HashMap::new();
        options.insert("aws_access_key_id".to_string(), creds.access_key_id.clone());
        options.insert("aws_secret_access_key".to_string(), creds.secret_access_key.clone());
        options.insert("aws_region".to_string(), creds.region.clone());
        options.insert("aws_endpoint".to_string(), creds.endpoint.clone());
        options.insert("aws_allow_http".to_string(), "true".to_string());

        // Create listing table options for Parquet files
        let listing_options = ListingOptions::new(Arc::new(
            datafusion::datasource::file_format::parquet::ParquetFormat::default(),
        ))
        .with_file_extension(".parquet");

        // Register the table
        // Note: This is a simplified approach. For production, we would:
        // 1. Use iceberg-datafusion to read the actual Iceberg manifest
        // 2. Handle schema evolution properly
        // 3. Support time travel queries
        self.ctx
            .register_listing_table(table_id, &data_path, listing_options, None, None)
            .await
            .context("Failed to register listing table")?;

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

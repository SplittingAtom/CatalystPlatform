//! S3 storage configuration module.
//!
//! This module handles S3 storage configuration for reading Parquet files.

pub mod read_cache;

use anyhow::Result;
use object_store::aws::AmazonS3Builder;
use std::sync::Arc;

/// S3 storage configuration.
#[derive(Debug, Clone)]
pub struct S3StorageConfig {
    pub endpoint: String,
    pub region: String,
    pub access_key_id: String,
    pub secret_access_key: String,
    pub bucket: String,
}

impl S3StorageConfig {
    /// Create an S3 object store from this configuration.
    pub fn build_object_store(&self) -> Result<Arc<dyn object_store::ObjectStore>> {
        let store = AmazonS3Builder::new()
            .with_endpoint(&self.endpoint)
            .with_region(&self.region)
            .with_access_key_id(&self.access_key_id)
            .with_secret_access_key(&self.secret_access_key)
            .with_bucket_name(&self.bucket)
            .with_allow_http(true) // Allow HTTP for local MinIO
            .build()?;

        Ok(Arc::new(store))
    }

    /// Create from environment variables.
    pub fn from_env() -> Result<Self> {
        use std::env;

        Ok(Self {
            endpoint: env::var("S3_ENDPOINT")
                .unwrap_or_else(|_| "http://localhost:9000".to_string()),
            region: env::var("S3_REGION").unwrap_or_else(|_| "us-east-1".to_string()),
            access_key_id: env::var("S3_ACCESS_KEY").unwrap_or_else(|_| "minioadmin".to_string()),
            secret_access_key: env::var("S3_SECRET_KEY")
                .unwrap_or_else(|_| "minioadmin".to_string()),
            bucket: env::var("S3_BUCKET").unwrap_or_else(|_| "catalyst".to_string()),
        })
    }
}

/// Parse an S3 URL into bucket and key.
pub fn parse_s3_url(url: &str) -> Result<(String, String)> {
    let url = url.strip_prefix("s3://").unwrap_or(url);
    let parts: Vec<&str> = url.splitn(2, '/').collect();

    if parts.len() < 2 {
        anyhow::bail!("Invalid S3 URL: {}", url);
    }

    Ok((parts[0].to_string(), parts[1].to_string()))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_parse_s3_url() {
        let (bucket, key) = parse_s3_url("s3://mybucket/path/to/file.parquet").unwrap();
        assert_eq!(bucket, "mybucket");
        assert_eq!(key, "path/to/file.parquet");

        let (bucket, key) = parse_s3_url("mybucket/path/to/file.parquet").unwrap();
        assert_eq!(bucket, "mybucket");
        assert_eq!(key, "path/to/file.parquet");
    }
}

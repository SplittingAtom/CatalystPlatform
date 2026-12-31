//! Group resolution client for Shield policy evaluation.
//!
//! Resolves user group memberships by calling the Python API, with an
//! in-memory TTL cache to avoid repeated HTTP calls for the same user.

use anyhow::{Context, Result};
use serde::Deserialize;
use std::collections::HashMap;
use std::sync::Arc;
use std::time::{Duration, Instant};
use tokio::sync::RwLock;
use tracing::{debug, warn};

use crate::config::GroupConfig;

/// A resolved user group.
#[derive(Debug, Clone, Deserialize)]
pub struct GroupInfo {
    pub id: String,
    pub name: String,
}

/// Response from the Python API group resolution endpoint.
#[derive(Debug, Clone, Deserialize)]
struct GroupResponse {
    user_id: String,
    groups: Vec<GroupInfo>,
    email: String,
    is_super_admin: bool,
}

/// Cached user context with expiration.
#[derive(Debug, Clone)]
struct CachedUserContext {
    group_ids: Vec<String>,
    group_names: Vec<String>,
    email: String,
    is_super_admin: bool,
    expires_at: Instant,
}

/// Resolved user context returned by the group resolver.
#[derive(Debug, Clone)]
pub struct ResolvedUserContext {
    pub group_ids: Vec<String>,
    pub group_names: Vec<String>,
    pub email: String,
    pub is_super_admin: bool,
}

/// HTTP client that resolves user groups from the Python API with TTL caching.
pub struct GroupResolver {
    client: reqwest::Client,
    base_url: String,
    cache: Arc<RwLock<HashMap<String, CachedUserContext>>>,
    ttl: Duration,
}

impl GroupResolver {
    /// Create a new group resolver from configuration.
    pub fn new(config: &GroupConfig) -> Result<Self> {
        let client = reqwest::Client::builder()
            .timeout(Duration::from_secs(5))
            .build()
            .context("Failed to create HTTP client for group resolver")?;

        Ok(Self {
            client,
            base_url: config.python_api_url.trim_end_matches('/').to_string(),
            cache: Arc::new(RwLock::new(HashMap::new())),
            ttl: Duration::from_secs(config.cache_ttl_seconds),
        })
    }

    /// Resolve groups for a user identified by their Supabase ID.
    ///
    /// Returns resolved user context on success, or an error. Callers should
    /// degrade gracefully (empty groups) on error.
    pub async fn resolve_groups(
        &self,
        supabase_id: &str,
        token: &str,
    ) -> Result<ResolvedUserContext> {
        // Validate supabase_id is a valid UUID format (hex digits and dashes)
        if !supabase_id
            .chars()
            .all(|c| c.is_ascii_hexdigit() || c == '-')
        {
            anyhow::bail!("Invalid supabase_id format: {}", supabase_id);
        }

        // Check cache first
        {
            let cache = self.cache.read().await;
            if let Some(cached) = cache.get(supabase_id) {
                if Instant::now() < cached.expires_at {
                    debug!("Group cache hit for user {}", supabase_id);
                    return Ok(ResolvedUserContext {
                        group_ids: cached.group_ids.clone(),
                        group_names: cached.group_names.clone(),
                        email: cached.email.clone(),
                        is_super_admin: cached.is_super_admin,
                    });
                }
            }
        }

        // Cache miss or expired — call Python API
        debug!("Resolving groups for user {} via Python API", supabase_id);

        let url = format!(
            "{}/users/by-supabase-id/{}/groups",
            self.base_url, supabase_id
        );

        let response = self
            .client
            .get(&url)
            .header("Authorization", format!("Bearer {}", token))
            .send()
            .await
            .context("Failed to reach Python API for group resolution")?;

        if !response.status().is_success() {
            let status = response.status();
            let body = response.text().await.unwrap_or_default();
            anyhow::bail!(
                "Group resolution failed for user {}: {} - {}",
                supabase_id,
                status,
                body
            );
        }

        let group_response: GroupResponse = response
            .json()
            .await
            .context("Failed to parse group resolution response")?;

        let resolved = ResolvedUserContext {
            group_ids: group_response.groups.iter().map(|g| g.id.clone()).collect(),
            group_names: group_response
                .groups
                .iter()
                .map(|g| g.name.clone())
                .collect(),
            email: group_response.email,
            is_super_admin: group_response.is_super_admin,
        };

        // Store in cache and periodically evict expired entries
        {
            let mut cache = self.cache.write().await;

            // Evict expired entries every 50 inserts to bound memory growth
            if cache.len() > 0 && cache.len() % 50 == 0 {
                let now = Instant::now();
                let before = cache.len();
                cache.retain(|_, v| v.expires_at > now);
                let evicted = before - cache.len();
                if evicted > 0 {
                    debug!("Evicted {} expired group cache entries", evicted);
                }
            }

            cache.insert(
                supabase_id.to_string(),
                CachedUserContext {
                    group_ids: resolved.group_ids.clone(),
                    group_names: resolved.group_names.clone(),
                    email: resolved.email.clone(),
                    is_super_admin: resolved.is_super_admin,
                    expires_at: Instant::now() + self.ttl,
                },
            );
        }

        debug!(
            "Resolved {} groups for user {}",
            resolved.group_ids.len(),
            supabase_id
        );

        Ok(resolved)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_group_resolver_creation() {
        let config = GroupConfig {
            python_api_url: "http://localhost:8000".to_string(),
            cache_ttl_seconds: 300,
        };
        let resolver = GroupResolver::new(&config);
        assert!(resolver.is_ok());
    }

    #[tokio::test]
    async fn test_cache_miss_without_server() {
        let config = GroupConfig {
            python_api_url: "http://localhost:19999".to_string(),
            cache_ttl_seconds: 300,
        };
        let resolver = GroupResolver::new(&config).unwrap();
        // Should fail gracefully since no server is running
        let result = resolver.resolve_groups("test-uuid", "fake-token").await;
        assert!(result.is_err());
    }
}

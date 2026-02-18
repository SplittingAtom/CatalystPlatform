//! Shield policy client for data access control.
//!
//! Calls the Shield microservice to evaluate data policies before query execution.
//! When the Shield service is unavailable, queries are allowed (fail-open).

pub mod masking;
pub mod models;
pub mod row_filter;

use anyhow::Result;
use tracing::{debug, info, warn};

use models::{EvalRequest, EvalResponse, EvalResult, MaskingDirective, RowFilterDirective, TableRef};

/// HTTP client for the Shield policy evaluation service.
#[derive(Clone)]
pub struct ShieldClient {
    client: reqwest::Client,
    base_url: String,
    enabled: bool,
}

impl ShieldClient {
    /// Create a new Shield client.
    pub fn new(base_url: &str, enabled: bool) -> Self {
        let client = reqwest::Client::builder()
            .timeout(std::time::Duration::from_secs(5))
            .build()
            .unwrap_or_default();

        Self {
            client,
            base_url: base_url.trim_end_matches('/').to_string(),
            enabled,
        }
    }

    /// Check if policy evaluation is enabled.
    pub fn is_enabled(&self) -> bool {
        self.enabled
    }

    /// Evaluate data policies for table access.
    ///
    /// Returns a list of evaluation results per table.
    /// If Shield is unreachable, returns allow-all (fail-open).
    pub async fn evaluate(&self, request: &EvalRequest) -> Result<EvalResponse> {
        if !self.enabled {
            // Return allow-all when disabled
            let results = request
                .tables
                .iter()
                .map(|t| EvalResult {
                    table: format!("{}.{}.{}", t.catalog, t.namespace, t.table),
                    allowed: true,
                    matched_policy: None,
                    denial_reason: None,
                })
                .collect();
            return Ok(EvalResponse { results, masking: vec![], row_filters: vec![] });
        }

        let url = format!("{}/evaluate", self.base_url);
        debug!("Evaluating policies via Shield: {}", url);

        match self.client.post(&url).json(request).send().await {
            Ok(response) => {
                if response.status().is_success() {
                    let eval_response: EvalResponse = response.json().await?;
                    info!(
                        "Shield evaluation: {} table(s) checked",
                        eval_response.results.len()
                    );
                    Ok(eval_response)
                } else {
                    let status = response.status();
                    let body = response.text().await.unwrap_or_default();
                    warn!("Shield returned error {}: {}", status, body);
                    // Fail-open: allow all on Shield error
                    Ok(Self::allow_all_response(request))
                }
            }
            Err(e) => {
                warn!("Shield unreachable (fail-open): {}", e);
                Ok(Self::allow_all_response(request))
            }
        }
    }

    /// Check table access and return an error if any table is denied.
    pub async fn check_table_access(
        &self,
        user_id: &str,
        user_groups: &[String],
        is_super_admin: bool,
        table_identifiers: &[String],
    ) -> Result<()> {
        if !self.enabled || table_identifiers.is_empty() {
            return Ok(());
        }

        let tables: Vec<TableRef> = table_identifiers
            .iter()
            .filter_map(|id| {
                let parts: Vec<&str> = id.split('.').collect();
                if parts.len() == 3 {
                    Some(TableRef {
                        catalog: parts[0].to_string(),
                        namespace: parts[1].to_string(),
                        table: parts[2].to_string(),
                    })
                } else {
                    warn!("Invalid table identifier for policy check: {}", id);
                    None
                }
            })
            .collect();

        if tables.is_empty() {
            return Ok(());
        }

        let request = EvalRequest {
            user_id: user_id.to_string(),
            user_groups: user_groups.to_vec(),
            is_super_admin,
            tables,
            user_email: String::new(),
            user_group_names: vec![],
        };

        let response = self.evaluate(&request).await?;

        let denied: Vec<&EvalResult> = response.results.iter().filter(|r| !r.allowed).collect();
        if !denied.is_empty() {
            let denied_tables: Vec<&str> = denied.iter().map(|r| r.table.as_str()).collect();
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

        Ok(())
    }

    /// Evaluate data policies and return access results, masking, and row filter directives.
    ///
    /// If Shield is unreachable, returns allow-all with no masking/filters (fail-open).
    pub async fn evaluate_with_masking(
        &self,
        user_id: &str,
        user_groups: &[String],
        is_super_admin: bool,
        table_identifiers: &[String],
    ) -> Result<(Vec<EvalResult>, Vec<MaskingDirective>, Vec<RowFilterDirective>)> {
        if !self.enabled || table_identifiers.is_empty() {
            let results: Vec<EvalResult> = table_identifiers
                .iter()
                .map(|id| EvalResult {
                    table: id.clone(),
                    allowed: true,
                    matched_policy: None,
                    denial_reason: None,
                })
                .collect();
            return Ok((results, vec![], vec![]));
        }

        let tables: Vec<TableRef> = table_identifiers
            .iter()
            .filter_map(|id| {
                let parts: Vec<&str> = id.split('.').collect();
                if parts.len() == 3 {
                    Some(TableRef {
                        catalog: parts[0].to_string(),
                        namespace: parts[1].to_string(),
                        table: parts[2].to_string(),
                    })
                } else {
                    warn!("Invalid table identifier for policy check: {}", id);
                    None
                }
            })
            .collect();

        if tables.is_empty() {
            return Ok((vec![], vec![], vec![]));
        }

        let request = EvalRequest {
            user_id: user_id.to_string(),
            user_groups: user_groups.to_vec(),
            is_super_admin,
            tables,
            user_email: String::new(),
            user_group_names: vec![],
        };

        let response = self.evaluate(&request).await?;
        Ok((response.results, response.masking, response.row_filters))
    }

    /// Evaluate data policies with full user context including email and group names.
    pub async fn evaluate_with_masking_full(
        &self,
        user_id: &str,
        user_groups: &[String],
        is_super_admin: bool,
        table_identifiers: &[String],
        user_email: &str,
        user_group_names: &[String],
    ) -> Result<(Vec<EvalResult>, Vec<MaskingDirective>, Vec<RowFilterDirective>)> {
        if !self.enabled || table_identifiers.is_empty() {
            let results: Vec<EvalResult> = table_identifiers
                .iter()
                .map(|id| EvalResult {
                    table: id.clone(),
                    allowed: true,
                    matched_policy: None,
                    denial_reason: None,
                })
                .collect();
            return Ok((results, vec![], vec![]));
        }

        let tables: Vec<TableRef> = table_identifiers
            .iter()
            .filter_map(|id| {
                let parts: Vec<&str> = id.split('.').collect();
                if parts.len() == 3 {
                    Some(TableRef {
                        catalog: parts[0].to_string(),
                        namespace: parts[1].to_string(),
                        table: parts[2].to_string(),
                    })
                } else {
                    warn!("Invalid table identifier for policy check: {}", id);
                    None
                }
            })
            .collect();

        if tables.is_empty() {
            return Ok((vec![], vec![], vec![]));
        }

        let request = EvalRequest {
            user_id: user_id.to_string(),
            user_groups: user_groups.to_vec(),
            is_super_admin,
            tables,
            user_email: user_email.to_string(),
            user_group_names: user_group_names.to_vec(),
        };

        let response = self.evaluate(&request).await?;
        Ok((response.results, response.masking, response.row_filters))
    }

    /// Generate an allow-all response (used for fail-open).
    fn allow_all_response(request: &EvalRequest) -> EvalResponse {
        let results = request
            .tables
            .iter()
            .map(|t| EvalResult {
                table: format!("{}.{}.{}", t.catalog, t.namespace, t.table),
                allowed: true,
                matched_policy: None,
                denial_reason: None,
            })
            .collect();
        EvalResponse { results, masking: vec![], row_filters: vec![] }
    }
}

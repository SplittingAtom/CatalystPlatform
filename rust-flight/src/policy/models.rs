//! Data models for Shield policy evaluation.

use serde::{Deserialize, Serialize};

/// Reference to an Iceberg table.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TableRef {
    pub catalog: String,
    pub namespace: String,
    pub table: String,
}

/// Request to evaluate data policies for table access.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct EvalRequest {
    pub user_id: String,
    pub user_groups: Vec<String>,
    pub is_super_admin: bool,
    pub tables: Vec<TableRef>,
}

/// Evaluation result for a single table.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct EvalResult {
    pub table: String,
    pub allowed: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub matched_policy: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub denial_reason: Option<String>,
}

/// Response from Shield policy evaluation.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct EvalResponse {
    pub results: Vec<EvalResult>,
}

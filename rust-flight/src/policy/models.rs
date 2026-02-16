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
    #[serde(default)]
    pub user_email: String,
    #[serde(default)]
    pub user_group_names: Vec<String>,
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

/// Describes how to mask a specific column in query results.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MaskingDirective {
    pub table: String,
    pub column: String,
    pub function: String,
    #[serde(default)]
    pub config: std::collections::HashMap<String, serde_json::Value>,
    pub matched_policy: String,
}

/// Describes a row-level filter to apply before query execution.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RowFilterDirective {
    pub table: String,
    pub expression: String,
    pub matched_policy: String,
}

/// Response from Shield policy evaluation.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct EvalResponse {
    pub results: Vec<EvalResult>,
    #[serde(default)]
    pub masking: Vec<MaskingDirective>,
    #[serde(default)]
    pub row_filters: Vec<RowFilterDirective>,
}

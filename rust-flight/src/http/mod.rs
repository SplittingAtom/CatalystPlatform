//! HTTP server module for browser-based SQL query execution.
//!
//! This module provides an HTTP endpoint for executing SQL queries via DataFusion,
//! allowing browsers to access the Rust data plane without gRPC/Flight.

use axum::{
    extract::State,
    http::{HeaderMap, HeaderValue, Method, StatusCode},
    routing::post,
    Json, Router,
};
use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::env;
use std::sync::Arc;
use tokio::sync::RwLock;
use tower_http::cors::CorsLayer;
use tracing::{debug, error, info, warn};

use crate::admission::{GateError, QueryGate};
use crate::flight::authenticator::{
    unauthenticated_outcome, AuthFailure, AuthOutcome, Authenticator,
};
use crate::flight::introspection::{Credential, EDGE_HEADER};
use crate::lake_gate::LakeReadGate;
use crate::query::executor::QueryExecutor;
use crate::query::policy_view::PolicyError;
use crate::query_limits::{
    QueryRateLimiter, RateLimited, ADMISSION_HEADER, RATE_LIMITED_CODE, RATE_LIMITED_DETAIL,
};
use arrow::array::Array;
use arrow::record_batch::RecordBatch;

/// Request body for SQL query execution.
#[derive(Debug, Deserialize)]
pub struct SqlRequest {
    /// SQL query to execute
    sql: String,
    /// Optional cap on returned rows (clamped to the server maximum). Rows past
    /// the cap are not produced; the response then sets `truncated`.
    #[serde(default)]
    max_rows: Option<usize>,
}

/// Request body for SQL EXPLAIN.
#[derive(Debug, Deserialize)]
pub struct ExplainRequest {
    /// SQL query to explain
    sql: String,
    /// Whether to use EXPLAIN ANALYZE (includes execution metrics)
    #[serde(default)]
    analyze: bool,
}

/// EXPLAIN result.
#[derive(Debug, Serialize)]
pub struct ExplainResult {
    /// Query execution plan as text
    plan: String,
    /// Execution time in milliseconds (only for EXPLAIN ANALYZE)
    #[serde(skip_serializing_if = "Option::is_none")]
    execution_time_ms: Option<u64>,
    /// Whether this was an EXPLAIN ANALYZE
    analyze: bool,
}

/// Column information in the result schema.
#[derive(Debug, Serialize)]
pub struct ColumnInfo {
    name: String,
    #[serde(rename = "type")]
    data_type: String,
}

/// Query execution result.
#[derive(Debug, Serialize)]
pub struct QueryResult {
    /// Schema describing the columns
    schema: Vec<ColumnInfo>,
    /// Columnar data (column_name -> values)
    data: HashMap<String, Vec<serde_json::Value>>,
    /// Number of rows returned
    row_count: usize,
    /// Execution time in milliseconds
    execution_time_ms: u64,
    /// True when more rows existed than the effective row cap allowed
    truncated: bool,
}

/// Error response.
#[derive(Debug, Serialize)]
pub struct ErrorResponse {
    error: String,
}

/// Handler error: a plain status + body, or a rate-limit refusal that also
/// carries `Retry-After`. `?` converts from the plain tuple form.
#[derive(Debug)]
pub enum HttpError {
    Plain(StatusCode, Json<ErrorResponse>),
    RateLimited(RateLimited),
    /// The lake-read gate refused the referenced tables (403).
    Denied(String),
    /// A data policy cannot be applied (e.g. hash mask with the default salt, 400).
    PolicyError(String),
}

impl From<(StatusCode, Json<ErrorResponse>)> for HttpError {
    fn from((status, body): (StatusCode, Json<ErrorResponse>)) -> Self {
        Self::Plain(status, body)
    }
}

impl axum::response::IntoResponse for HttpError {
    fn into_response(self) -> axum::response::Response {
        match self {
            Self::Plain(status, body) => (status, body).into_response(),
            Self::Denied(message) => (
                StatusCode::FORBIDDEN,
                Json(serde_json::json!({
                    "detail": message, "error": message, "error_code": "POLICY_DENIED",
                })),
            )
                .into_response(),
            Self::PolicyError(message) => (
                StatusCode::BAD_REQUEST,
                Json(serde_json::json!({
                    "detail": message, "error": message, "error_code": "POLICY_ERROR",
                })),
            )
                .into_response(),
            Self::RateLimited(limited) => {
                // `error` keeps older readers (the API's DataFusionClient) working;
                // `detail` + `error_code` follow the query error envelope.
                let body = serde_json::json!({
                    "detail": RATE_LIMITED_DETAIL,
                    "error": RATE_LIMITED_DETAIL,
                    "error_code": RATE_LIMITED_CODE,
                });
                (
                    StatusCode::TOO_MANY_REQUESTS,
                    [(
                        axum::http::header::RETRY_AFTER,
                        limited.retry_after_secs.to_string(),
                    )],
                    Json(body),
                )
                    .into_response()
            }
        }
    }
}

/// Count this query against the caller's rate limit (CAT-256). Skipped when
/// there is no introspected principal (auth disabled / deprecated local_jwt).
async fn enforce_rate_limit(
    limiter: &QueryRateLimiter,
    headers: &HeaderMap,
    principal: Option<&crate::flight::introspection::Principal>,
) -> Result<(), HttpError> {
    let Some(principal) = principal else {
        return Ok(());
    };
    let admitted = headers.get(ADMISSION_HEADER).and_then(|v| v.to_str().ok());
    limiter
        .check(&principal.sub, admitted)
        .await
        .map_err(HttpError::RateLimited)
}

/// Ask the lake-read gate about the tables `sql` references (CAT-253).
async fn enforce_lake_gate(
    gate: &dyn LakeReadGate,
    principal: Option<&crate::flight::introspection::Principal>,
    sql: &str,
) -> Result<(), HttpError> {
    let tables = crate::query::sql_parser::extract_table_references(sql);
    gate.check(principal, crate::lake_gate::ReadScope::Tables(&tables))
        .await
        .map_err(|denied| HttpError::Denied(denied.to_string()))
}

/// Shared application state.
#[derive(Clone)]
pub struct AppState {
    executor: Arc<RwLock<QueryExecutor>>,
    authenticator: Option<Arc<Authenticator>>,
    /// CAT-259: per-pod admission control + query deadline.
    gate: Arc<QueryGate>,
    /// CAT-256: per-principal query rate limit.
    limiter: Arc<QueryRateLimiter>,
    /// CAT-253: lake-read permission gate.
    lake_gate: Arc<dyn LakeReadGate>,
}

/// Create the HTTP router for query execution.
pub fn create_router(
    executor: Arc<RwLock<QueryExecutor>>,
    authenticator: Option<Arc<Authenticator>>,
    gate: Arc<QueryGate>,
    limiter: Arc<QueryRateLimiter>,
    lake_gate: Arc<dyn LakeReadGate>,
) -> Router {
    let state = AppState {
        executor,
        authenticator,
        gate,
        limiter,
        lake_gate,
    };

    // Configure CORS with explicit allowed origins
    let cors = build_cors_layer();

    Router::new()
        .route("/query", post(execute_sql))
        .route("/explain", post(explain_sql))
        .route("/cache/invalidate", post(invalidate_cache))
        .route("/cache/status", axum::routing::get(cache_status))
        .route("/health", axum::routing::get(health_check))
        .layer(axum::middleware::map_response(add_retry_after))
        .layer(cors)
        .with_state(state)
}

/// Build CORS layer with configured allowed origins.
/// Reads CORS_ALLOWED_ORIGINS env var (comma-separated list) or defaults to localhost:3000.
fn build_cors_layer() -> CorsLayer {
    let origins_str = env::var("CORS_ALLOWED_ORIGINS")
        .unwrap_or_else(|_| "http://localhost:3000,http://192.168.1.18:3000".to_string());

    let allowed_origins: Vec<HeaderValue> = origins_str
        .split(',')
        .filter_map(|origin| {
            origin.trim().parse::<HeaderValue>().ok().or_else(|| {
                warn!("Invalid CORS origin: {}", origin);
                None
            })
        })
        .collect();

    if allowed_origins.is_empty() {
        warn!("No valid CORS origins configured, defaulting to localhost:3000");
        CorsLayer::new()
            .allow_origin("http://localhost:3000".parse::<HeaderValue>().unwrap())
            .allow_methods([Method::GET, Method::POST, Method::OPTIONS])
            .allow_headers([
                axum::http::header::AUTHORIZATION,
                axum::http::header::CONTENT_TYPE,
            ])
            .allow_credentials(true)
    } else {
        info!("CORS allowed origins: {:?}", allowed_origins);
        CorsLayer::new()
            .allow_origin(allowed_origins)
            .allow_methods([Method::GET, Method::POST, Method::OPTIONS])
            .allow_headers([
                axum::http::header::AUTHORIZATION,
                axum::http::header::CONTENT_TYPE,
            ])
            .allow_credentials(true)
    }
}

/// Health check endpoint.
async fn health_check() -> &'static str {
    "OK"
}

/// The credential a request carries (`Authorization: Bearer` or `X-API-Key`).
fn request_credential(headers: &HeaderMap) -> Option<Credential> {
    let authorization = headers.get("authorization").and_then(|v| v.to_str().ok());
    let api_key = headers.get("x-api-key").and_then(|v| v.to_str().ok());
    Credential::from_headers(authorization, api_key)
}

/// Authenticate a request (pass-through when auth is disabled). Fails closed
/// with a generic message: never why a credential was rejected.
async fn authenticate(
    headers: &HeaderMap,
    authenticator: &Option<Arc<Authenticator>>,
) -> Result<AuthOutcome, (StatusCode, Json<ErrorResponse>)> {
    let credential = request_credential(headers);
    let Some(authenticator) = authenticator else {
        return Ok(unauthenticated_outcome(credential));
    };
    // Behind Traefik the client address arrives in X-Forwarded-For, trusted
    // only when the edge header proves the request crossed Traefik (CAT-204).
    let forwarded = headers.get("x-forwarded-for").and_then(|v| v.to_str().ok());
    let edge = headers.get(EDGE_HEADER).and_then(|v| v.to_str().ok());
    let ip = authenticator.resolve_client_ip(edge, forwarded, None);
    authenticator
        .authenticate(credential, ip)
        .await
        .map_err(|failure| {
            let status = match failure {
                AuthFailure::Unavailable => StatusCode::SERVICE_UNAVAILABLE,
                AuthFailure::Missing | AuthFailure::Invalid => StatusCode::UNAUTHORIZED,
            };
            (
                status,
                Json(ErrorResponse {
                    error: failure.message().to_string(),
                }),
            )
        })
}

/// Convert Arrow DataType to string representation.
fn arrow_type_to_string(data_type: &arrow::datatypes::DataType) -> String {
    use arrow::datatypes::DataType;
    match data_type {
        DataType::Null => "null".to_string(),
        DataType::Boolean => "boolean".to_string(),
        DataType::Int8 => "int8".to_string(),
        DataType::Int16 => "int16".to_string(),
        DataType::Int32 => "int32".to_string(),
        DataType::Int64 => "int64".to_string(),
        DataType::UInt8 => "uint8".to_string(),
        DataType::UInt16 => "uint16".to_string(),
        DataType::UInt32 => "uint32".to_string(),
        DataType::UInt64 => "uint64".to_string(),
        DataType::Float16 => "float16".to_string(),
        DataType::Float32 => "float32".to_string(),
        DataType::Float64 => "float64".to_string(),
        DataType::Timestamp(_, _) => "timestamp".to_string(),
        DataType::Date32 => "date".to_string(),
        DataType::Date64 => "date".to_string(),
        DataType::Time32(_) => "time".to_string(),
        DataType::Time64(_) => "time".to_string(),
        DataType::Duration(_) => "duration".to_string(),
        DataType::Interval(_) => "interval".to_string(),
        DataType::Binary => "binary".to_string(),
        DataType::FixedSizeBinary(_) => "binary".to_string(),
        DataType::LargeBinary => "binary".to_string(),
        DataType::Utf8 => "string".to_string(),
        DataType::LargeUtf8 => "string".to_string(),
        DataType::Utf8View => "string".to_string(),
        DataType::BinaryView => "binary".to_string(),
        DataType::List(_) => "list".to_string(),
        DataType::FixedSizeList(_, _) => "list".to_string(),
        DataType::LargeList(_) => "list".to_string(),
        DataType::Struct(_) => "struct".to_string(),
        DataType::Union(_, _) => "union".to_string(),
        DataType::Dictionary(_, _) => "dictionary".to_string(),
        DataType::Decimal128(_, _) => "decimal".to_string(),
        DataType::Decimal256(_, _) => "decimal".to_string(),
        DataType::Map(_, _) => "map".to_string(),
        _ => "unknown".to_string(),
    }
}

/// Convert Arrow array to JSON values.
fn array_to_json_values(array: &dyn arrow::array::Array) -> Vec<serde_json::Value> {
    use arrow::array::*;
    use arrow::datatypes::DataType;
    use serde_json::Value;

    let len = array.len();
    let mut values = Vec::with_capacity(len);

    match array.data_type() {
        DataType::Null => {
            for _ in 0..len {
                values.push(Value::Null);
            }
        }
        DataType::Boolean => {
            let arr = array.as_any().downcast_ref::<BooleanArray>().unwrap();
            for i in 0..len {
                if arr.is_null(i) {
                    values.push(Value::Null);
                } else {
                    values.push(Value::Bool(arr.value(i)));
                }
            }
        }
        DataType::Int8 => {
            let arr = array.as_any().downcast_ref::<Int8Array>().unwrap();
            for i in 0..len {
                if arr.is_null(i) {
                    values.push(Value::Null);
                } else {
                    values.push(Value::Number(arr.value(i).into()));
                }
            }
        }
        DataType::Int16 => {
            let arr = array.as_any().downcast_ref::<Int16Array>().unwrap();
            for i in 0..len {
                if arr.is_null(i) {
                    values.push(Value::Null);
                } else {
                    values.push(Value::Number(arr.value(i).into()));
                }
            }
        }
        DataType::Int32 => {
            let arr = array.as_any().downcast_ref::<Int32Array>().unwrap();
            for i in 0..len {
                if arr.is_null(i) {
                    values.push(Value::Null);
                } else {
                    values.push(Value::Number(arr.value(i).into()));
                }
            }
        }
        DataType::Int64 => {
            let arr = array.as_any().downcast_ref::<Int64Array>().unwrap();
            for i in 0..len {
                if arr.is_null(i) {
                    values.push(Value::Null);
                } else {
                    values.push(Value::Number(arr.value(i).into()));
                }
            }
        }
        DataType::UInt8 => {
            let arr = array.as_any().downcast_ref::<UInt8Array>().unwrap();
            for i in 0..len {
                if arr.is_null(i) {
                    values.push(Value::Null);
                } else {
                    values.push(Value::Number(arr.value(i).into()));
                }
            }
        }
        DataType::UInt16 => {
            let arr = array.as_any().downcast_ref::<UInt16Array>().unwrap();
            for i in 0..len {
                if arr.is_null(i) {
                    values.push(Value::Null);
                } else {
                    values.push(Value::Number(arr.value(i).into()));
                }
            }
        }
        DataType::UInt32 => {
            let arr = array.as_any().downcast_ref::<UInt32Array>().unwrap();
            for i in 0..len {
                if arr.is_null(i) {
                    values.push(Value::Null);
                } else {
                    values.push(Value::Number(arr.value(i).into()));
                }
            }
        }
        DataType::UInt64 => {
            let arr = array.as_any().downcast_ref::<UInt64Array>().unwrap();
            for i in 0..len {
                if arr.is_null(i) {
                    values.push(Value::Null);
                } else {
                    values.push(Value::Number(arr.value(i).into()));
                }
            }
        }
        DataType::Float32 => {
            let arr = array.as_any().downcast_ref::<Float32Array>().unwrap();
            for i in 0..len {
                if arr.is_null(i) {
                    values.push(Value::Null);
                } else {
                    let v = arr.value(i) as f64;
                    values.push(
                        serde_json::Number::from_f64(v)
                            .map(Value::Number)
                            .unwrap_or(Value::Null),
                    );
                }
            }
        }
        DataType::Float64 => {
            let arr = array.as_any().downcast_ref::<Float64Array>().unwrap();
            for i in 0..len {
                if arr.is_null(i) {
                    values.push(Value::Null);
                } else {
                    let v = arr.value(i);
                    values.push(
                        serde_json::Number::from_f64(v)
                            .map(Value::Number)
                            .unwrap_or(Value::Null),
                    );
                }
            }
        }
        DataType::Utf8 => {
            let arr = array.as_any().downcast_ref::<StringArray>().unwrap();
            for i in 0..len {
                if arr.is_null(i) {
                    values.push(Value::Null);
                } else {
                    values.push(Value::String(arr.value(i).to_string()));
                }
            }
        }
        DataType::LargeUtf8 => {
            let arr = array.as_any().downcast_ref::<LargeStringArray>().unwrap();
            for i in 0..len {
                if arr.is_null(i) {
                    values.push(Value::Null);
                } else {
                    values.push(Value::String(arr.value(i).to_string()));
                }
            }
        }
        DataType::Utf8View => {
            let arr = array.as_any().downcast_ref::<StringViewArray>().unwrap();
            for i in 0..len {
                if arr.is_null(i) {
                    values.push(Value::Null);
                } else {
                    values.push(Value::String(arr.value(i).to_string()));
                }
            }
        }
        DataType::Date32 => {
            let arr = array.as_any().downcast_ref::<Date32Array>().unwrap();
            for i in 0..len {
                if arr.is_null(i) {
                    values.push(Value::Null);
                } else {
                    // Convert days since epoch to date string
                    let days = arr.value(i);
                    let date = chrono::NaiveDate::from_num_days_from_ce_opt(days + 719163);
                    values.push(
                        date.map(|d| Value::String(d.to_string()))
                            .unwrap_or(Value::Null),
                    );
                }
            }
        }
        DataType::Date64 => {
            let arr = array.as_any().downcast_ref::<Date64Array>().unwrap();
            for i in 0..len {
                if arr.is_null(i) {
                    values.push(Value::Null);
                } else {
                    // Convert milliseconds since epoch to date string
                    let ms = arr.value(i);
                    let dt = chrono::DateTime::from_timestamp_millis(ms);
                    values.push(
                        dt.map(|d| Value::String(d.format("%Y-%m-%d").to_string()))
                            .unwrap_or(Value::Null),
                    );
                }
            }
        }
        DataType::Timestamp(_, _) => {
            // Handle timestamps by converting to string
            let arr = array.as_any().downcast_ref::<TimestampMicrosecondArray>();
            if let Some(arr) = arr {
                for i in 0..len {
                    if arr.is_null(i) {
                        values.push(Value::Null);
                    } else {
                        let us = arr.value(i);
                        let dt = chrono::DateTime::from_timestamp_micros(us);
                        values.push(
                            dt.map(|d| Value::String(d.to_rfc3339()))
                                .unwrap_or(Value::Null),
                        );
                    }
                }
            } else {
                // Try other timestamp types
                for i in 0..len {
                    if array.is_null(i) {
                        values.push(Value::Null);
                    } else {
                        values.push(Value::String("<timestamp>".to_string()));
                    }
                }
            }
        }
        DataType::Decimal128(_, scale) => {
            let arr = array.as_any().downcast_ref::<Decimal128Array>().unwrap();
            let scale = *scale as i32;
            for i in 0..len {
                if arr.is_null(i) {
                    values.push(Value::Null);
                } else {
                    let v = arr.value(i);
                    // Convert to f64 with proper scale
                    let f = v as f64 / 10_f64.powi(scale);
                    values.push(
                        serde_json::Number::from_f64(f)
                            .map(Value::Number)
                            .unwrap_or(Value::Null),
                    );
                }
            }
        }
        _ => {
            // Fallback: convert to string representation
            for i in 0..len {
                if array.is_null(i) {
                    values.push(Value::Null);
                } else {
                    values.push(Value::String("<complex>".to_string()));
                }
            }
        }
    }

    values
}

/// Maximum query length in bytes (100KB).
const MAX_QUERY_LENGTH: usize = 100_000;

/// Server-side ceiling on rows returned by POST /query (matches the Python
/// API's DUCKDB_MAX_RESULT_ROWS default). Override: FLIGHT_HTTP_MAX_RESULT_ROWS.
const DEFAULT_MAX_RESULT_ROWS: usize = 1_000_000;

fn server_max_result_rows() -> usize {
    env::var("FLIGHT_HTTP_MAX_RESULT_ROWS")
        .ok()
        .and_then(|v| v.parse().ok())
        .filter(|n: &usize| *n > 0)
        .unwrap_or(DEFAULT_MAX_RESULT_ROWS)
}

/// The row cap for one request: the caller's `max_rows`, never above the
/// server maximum, never zero.
fn effective_row_cap(requested: Option<usize>, server_max: usize) -> usize {
    requested.map_or(server_max, |n| n.clamp(1, server_max))
}

/// Keep the first `cap` rows of `batches`. Returns (batches, truncated).
fn truncate_batches(batches: Vec<RecordBatch>, cap: usize) -> (Vec<RecordBatch>, bool) {
    let total: usize = batches.iter().map(|b| b.num_rows()).sum();
    if total <= cap {
        return (batches, false);
    }
    let mut remaining = cap;
    let kept = batches
        .into_iter()
        .filter_map(|b| {
            if remaining == 0 {
                return None;
            }
            let take = remaining.min(b.num_rows());
            remaining -= take;
            Some(b.slice(0, take))
        })
        .collect();
    (kept, true)
}

/// SQL keywords that are blocked via HTTP endpoint (DDL/DML).
/// Only SELECT queries are allowed.
const BLOCKED_SQL_KEYWORDS: &[&str] = &[
    "DROP", "DELETE", "TRUNCATE", "ALTER", "CREATE", "INSERT", "UPDATE", "GRANT", "REVOKE",
    "VACUUM", "ANALYZE",
];

/// Validate SQL query for safety.
fn validate_sql(sql: &str) -> Result<(), (StatusCode, Json<ErrorResponse>)> {
    // Check length
    if sql.len() > MAX_QUERY_LENGTH {
        return Err((
            StatusCode::BAD_REQUEST,
            Json(ErrorResponse {
                error: format!("Query exceeds maximum length ({} bytes)", MAX_QUERY_LENGTH),
            }),
        ));
    }

    // Check for blocked keywords (DDL/DML)
    let sql_upper = sql.to_uppercase();
    let first_word = sql_upper.split_whitespace().next().unwrap_or("");

    for keyword in BLOCKED_SQL_KEYWORDS {
        if first_word == *keyword {
            return Err((
                StatusCode::BAD_REQUEST,
                Json(ErrorResponse {
                    error: format!("DDL/DML statement '{}' not allowed via HTTP endpoint. Only SELECT queries are permitted.", keyword),
                }),
            ));
        }
    }

    Ok(())
}

/// Sanitize error message for client response.
/// Prevents leaking internal details while providing useful feedback.
fn sanitize_error(error: &str) -> String {
    let error_lower = error.to_lowercase();

    if error_lower.contains("table not found")
        || error_lower.contains("relation") && error_lower.contains("does not exist")
    {
        "Table not found".to_string()
    } else if error_lower.contains("permission denied") || error_lower.contains("access denied") {
        "Access denied".to_string()
    } else if error_lower.contains("column") && error_lower.contains("not found") {
        "Column not found".to_string()
    } else if error_lower.contains("syntax error") {
        "SQL syntax error".to_string()
    } else if error_lower.contains("timeout") {
        "Query timed out".to_string()
    } else if error_lower.contains("connection") {
        "Database connection error".to_string()
    } else {
        // Generic message for unknown errors
        "Query execution failed".to_string()
    }
}

/// Map an admission/deadline failure to an HTTP error (CAT-259).
fn gate_error_response(e: GateError, sql: &str) -> (StatusCode, Json<ErrorResponse>) {
    let status = match &e {
        GateError::Busy => StatusCode::TOO_MANY_REQUESTS,
        GateError::Timeout(_) => {
            warn!(
                "Query cancelled at server deadline (sql hash {:016x})",
                sql_hash(sql)
            );
            StatusCode::GATEWAY_TIMEOUT
        }
    };
    (
        status,
        Json(ErrorResponse {
            error: e.to_string(),
        }),
    )
}

/// Stable short hash so logs can correlate a query without printing it twice.
fn sql_hash(sql: &str) -> u64 {
    use std::hash::{Hash, Hasher};
    let mut h = std::collections::hash_map::DefaultHasher::new();
    sql.hash(&mut h);
    h.finish()
}

/// Tell clients when to retry a busy (429) response.
async fn add_retry_after(mut response: axum::response::Response) -> axum::response::Response {
    if response.status() == StatusCode::TOO_MANY_REQUESTS
        && !response
            .headers()
            .contains_key(axum::http::header::RETRY_AFTER)
    {
        response.headers_mut().insert(
            axum::http::header::RETRY_AFTER,
            axum::http::HeaderValue::from(crate::admission::RETRY_AFTER_SECS),
        );
    }
    response
}

/// Execute SQL query and return results as JSON.
async fn execute_sql(
    State(state): State<AppState>,
    headers: HeaderMap,
    Json(request): Json<SqlRequest>,
) -> Result<Json<QueryResult>, HttpError> {
    // Validate authentication
    let AuthOutcome { token, principal } = authenticate(&headers, &state.authenticator).await?;

    let sql = request.sql.trim();
    if sql.is_empty() {
        return Err(HttpError::from((
            StatusCode::BAD_REQUEST,
            Json(ErrorResponse {
                error: "Empty SQL query".to_string(),
            }),
        )));
    }

    // Validate SQL for safety (block DDL/DML, check length)
    validate_sql(sql)?;
    enforce_lake_gate(state.lake_gate.as_ref(), principal.as_ref(), sql).await?;
    enforce_rate_limit(&state.limiter, &headers, principal.as_ref()).await?;

    info!("HTTP query: {}", sql);
    let start = std::time::Instant::now();

    // Execute the query, asking the plan for one row past the cap so a
    // truncated result is detectable without producing the rest.
    let row_cap = effective_row_cap(request.max_rows, server_max_result_rows());
    let (batches, truncated) = state
        .gate
        .run(async {
            let executor = state.executor.read().await;
            // Shield masks and row filters are applied inside the plan
            // (CAT-283); the batches need no column-name post-processing.
            let batches = executor
                .execute_sql_capped(
                    sql,
                    token.as_deref(),
                    principal.as_ref(),
                    Some(row_cap.saturating_add(1)),
                )
                .await
                .map_err(executor_error)?;
            Ok::<_, HttpError>(truncate_batches(batches, row_cap))
        })
        .await
        .map_err(|e| gate_error_response(e, sql))??;

    let execution_time_ms = start.elapsed().as_millis() as u64;

    // Convert Arrow batches to columnar JSON
    let mut schema = Vec::new();
    let col_count = batches.first().map(|b| b.num_columns()).unwrap_or(0);
    let mut data: HashMap<String, Vec<serde_json::Value>> = HashMap::with_capacity(col_count);
    let mut row_count = 0;

    // Extract schema from first batch
    if let Some(first_batch) = batches.first() {
        for field in first_batch.schema().fields() {
            schema.push(ColumnInfo {
                name: field.name().clone(),
                data_type: arrow_type_to_string(field.data_type()),
            });
            data.insert(field.name().clone(), Vec::new());
        }
    }

    // Extract data from all batches
    for batch in &batches {
        row_count += batch.num_rows();
        for (i, field) in batch.schema().fields().iter().enumerate() {
            let column = batch.column(i);
            let values = array_to_json_values(column.as_ref());
            if let Some(col_data) = data.get_mut(field.name()) {
                col_data.extend(values);
            }
        }
    }

    debug!(
        "Query returned {} rows in {}ms",
        row_count, execution_time_ms
    );

    Ok(Json(QueryResult {
        schema,
        data,
        row_count,
        execution_time_ms,
        truncated,
    }))
}

/// Map an executor error: a data policy that cannot be applied is 400
/// POLICY_ERROR (fail closed); everything else via [`query_error_response`].
fn executor_error(e: anyhow::Error) -> HttpError {
    match e.downcast_ref::<PolicyError>() {
        Some(p) => HttpError::PolicyError(p.0.clone()),
        None => query_error_response(e).into(),
    }
}

/// Map an executor error to an HTTP response: read-only refusals are the
/// caller's fault (400, with a clear message); anything else is a sanitized 500.
fn query_error_response(e: anyhow::Error) -> (StatusCode, Json<ErrorResponse>) {
    let full = format!("{:#}", e);
    if crate::query::executor::is_read_only_violation(&full) {
        warn!("Refused non-read-only statement: {}", full);
        return (
            StatusCode::BAD_REQUEST,
            Json(ErrorResponse {
                error: "Only read-only queries (SELECT, WITH, EXPLAIN) are permitted".to_string(),
            }),
        );
    }
    if crate::query::executor::is_table_reference_violation(&full) {
        return (
            StatusCode::BAD_REQUEST,
            Json(ErrorResponse {
                error: crate::query::executor::TABLE_REFERENCE_REFUSAL.to_string(),
            }),
        );
    }
    error!("Query execution failed: {}", full);
    (
        StatusCode::INTERNAL_SERVER_ERROR,
        Json(ErrorResponse {
            error: sanitize_error(&full),
        }),
    )
}

/// Get execution plan for SQL query.
async fn explain_sql(
    State(state): State<AppState>,
    headers: HeaderMap,
    Json(request): Json<ExplainRequest>,
) -> Result<Json<ExplainResult>, HttpError> {
    // Validate authentication
    let AuthOutcome { token, principal } = authenticate(&headers, &state.authenticator).await?;

    let sql = request.sql.trim();
    if sql.is_empty() {
        return Err(HttpError::from((
            StatusCode::BAD_REQUEST,
            Json(ErrorResponse {
                error: "Empty SQL query".to_string(),
            }),
        )));
    }

    // Validate SQL for safety (block DDL/DML, check length)
    validate_sql(sql)?;
    enforce_lake_gate(state.lake_gate.as_ref(), principal.as_ref(), sql).await?;
    enforce_rate_limit(&state.limiter, &headers, principal.as_ref()).await?;

    // Build EXPLAIN query
    let explain_prefix = if request.analyze {
        "EXPLAIN ANALYZE"
    } else {
        "EXPLAIN"
    };
    let explain_sql = format!("{} {}", explain_prefix, sql);

    info!("HTTP explain: {}", explain_sql);
    let start = std::time::Instant::now();

    // Execute the EXPLAIN query. The plan is built over the same policy views
    // as the query itself, so EXPLAIN ANALYZE output is masked/filtered too.
    // EXPLAIN ANALYZE runs the query, so it goes through the gate too (CAT-259).
    let batches = state
        .gate
        .run(async {
            let executor = state.executor.read().await;
            let batches = executor
                .execute_sql_as(&explain_sql, token.as_deref(), principal.as_ref())
                .await
                .map_err(|e| {
                    if let Some(p) = e.downcast_ref::<PolicyError>() {
                        return HttpError::PolicyError(p.0.clone());
                    }
                    let error_str = e.to_string();
                    error!("Explain execution failed: {}", error_str);
                    HttpError::from((
                        StatusCode::INTERNAL_SERVER_ERROR,
                        Json(ErrorResponse {
                            error: sanitize_error(&error_str),
                        }),
                    ))
                })?;
            Ok::<_, HttpError>(batches)
        })
        .await
        .map_err(|e| gate_error_response(e, &explain_sql))??;

    let execution_time_ms = start.elapsed().as_millis() as u64;

    // Extract plan text from result batches
    // DataFusion EXPLAIN returns two columns: plan_type (logical/physical) and plan (text)
    let mut plan_sections: Vec<String> = Vec::new();

    for batch in &batches {
        // DataFusion returns (plan_type, plan) - we need column 1 for the actual plan
        let plan_col_idx = if batch.num_columns() > 1 { 1 } else { 0 };
        let type_col_idx = 0;

        let plan_column = batch.column(plan_col_idx);
        let type_column = if batch.num_columns() > 1 {
            Some(batch.column(type_col_idx))
        } else {
            None
        };

        // Extract plan text
        if let Some(plan_array) = plan_column
            .as_any()
            .downcast_ref::<arrow::array::StringArray>()
        {
            let type_array =
                type_column.and_then(|c| c.as_any().downcast_ref::<arrow::array::StringArray>());

            for i in 0..plan_array.len() {
                if !plan_array.is_null(i) {
                    let plan_text = plan_array.value(i);
                    // Include plan type header if available
                    if let Some(types) = type_array {
                        if !types.is_null(i) {
                            let plan_type = types.value(i);
                            plan_sections.push(format!(
                                "== {} ==\n{}",
                                plan_type.to_uppercase(),
                                plan_text
                            ));
                        } else {
                            plan_sections.push(plan_text.to_string());
                        }
                    } else {
                        plan_sections.push(plan_text.to_string());
                    }
                }
            }
        } else if let Some(plan_array) = plan_column
            .as_any()
            .downcast_ref::<arrow::array::LargeStringArray>()
        {
            for i in 0..plan_array.len() {
                if !plan_array.is_null(i) {
                    plan_sections.push(plan_array.value(i).to_string());
                }
            }
        }
    }

    let plan = plan_sections.join("\n\n");

    debug!(
        "Explain returned {} sections in {}ms",
        plan_sections.len(),
        execution_time_ms
    );

    Ok(Json(ExplainResult {
        plan,
        execution_time_ms: if request.analyze {
            Some(execution_time_ms)
        } else {
            None
        },
        analyze: request.analyze,
    }))
}

/// Request body for cache invalidation.
#[derive(Debug, Deserialize)]
pub struct InvalidateCacheRequest {
    /// Optional specific table to invalidate. If omitted, invalidates all.
    #[serde(default)]
    table: Option<String>,
}

/// Cache invalidation response.
#[derive(Debug, Serialize)]
pub struct InvalidateCacheResponse {
    /// Whether the operation succeeded
    success: bool,
    /// Human-readable message
    message: String,
    /// Tables that were invalidated
    invalidated: Vec<String>,
}

/// Cache status response.
#[derive(Debug, Serialize)]
pub struct CacheStatusResponse {
    /// Number of cached tables
    cached_table_count: usize,
    /// List of cached table IDs
    cached_tables: Vec<String>,
    /// CAT-266: shared Iceberg byte-range cache counters.
    read_cache: crate::storage::read_cache::ReadCacheStats,
}

/// Invalidate table cache (all or specific table).
async fn invalidate_cache(
    State(state): State<AppState>,
    headers: HeaderMap,
    Json(request): Json<InvalidateCacheRequest>,
) -> Result<Json<InvalidateCacheResponse>, (StatusCode, Json<ErrorResponse>)> {
    // The table cache is shared by every caller: clearing it is an admin
    // action (security review). Fail closed without an introspected principal.
    let AuthOutcome { principal, .. } = authenticate(&headers, &state.authenticator).await?;
    if state.authenticator.is_some() && !principal.as_ref().is_some_and(|p| p.is_super_admin) {
        return Err((
            StatusCode::FORBIDDEN,
            Json(ErrorResponse {
                error: "Access denied".to_string(),
            }),
        ));
    }

    let mut executor = state.executor.write().await;

    if let Some(table_id) = &request.table {
        let cached = executor.registered_table_ids();
        let was_cached = cached.contains(table_id);
        executor.invalidate_table(table_id);
        info!(
            "Cache invalidation for table: {} (was_cached={})",
            table_id, was_cached
        );
        Ok(Json(InvalidateCacheResponse {
            success: true,
            message: if was_cached {
                format!("Invalidated table {}", table_id)
            } else {
                format!("Table {} was not cached", table_id)
            },
            invalidated: if was_cached {
                vec![table_id.clone()]
            } else {
                vec![]
            },
        }))
    } else {
        let cached = executor.registered_table_ids();
        let count = cached.len();
        executor.reset_session();
        info!("Cache invalidation: cleared all {} cached tables", count);
        Ok(Json(InvalidateCacheResponse {
            success: true,
            message: format!("Invalidated all {} cached tables", count),
            invalidated: cached,
        }))
    }
}

/// Get cache status (list of cached tables).
async fn cache_status(
    State(state): State<AppState>,
    headers: HeaderMap,
) -> Result<Json<CacheStatusResponse>, (StatusCode, Json<ErrorResponse>)> {
    // Validate authentication
    authenticate(&headers, &state.authenticator).await?;

    let executor = state.executor.read().await;
    let cached = executor.registered_table_ids();

    Ok(Json(CacheStatusResponse {
        cached_table_count: cached.len(),
        cached_tables: cached,
        read_cache: crate::storage::read_cache::global_stats().await,
    }))
}

#[cfg(test)]
mod row_cap_tests {
    use super::{effective_row_cap, truncate_batches};
    use arrow::array::Int64Array;
    use arrow::datatypes::{DataType, Field, Schema};
    use arrow::record_batch::RecordBatch;
    use std::sync::Arc;

    fn batch(n: i64) -> RecordBatch {
        let schema = Arc::new(Schema::new(vec![Field::new("x", DataType::Int64, false)]));
        RecordBatch::try_new(schema, vec![Arc::new(Int64Array::from_iter_values(0..n))]).unwrap()
    }

    #[test]
    fn cap_defaults_to_server_max_and_clamps() {
        assert_eq!(effective_row_cap(None, 1000), 1000);
        assert_eq!(effective_row_cap(Some(50), 1000), 50);
        assert_eq!(effective_row_cap(Some(5000), 1000), 1000);
        assert_eq!(effective_row_cap(Some(0), 1000), 1);
    }

    #[test]
    fn truncate_keeps_first_rows_across_batches() {
        let (kept, truncated) = truncate_batches(vec![batch(3), batch(3), batch(3)], 5);
        assert!(truncated);
        assert_eq!(kept.iter().map(|b| b.num_rows()).sum::<usize>(), 5);
        assert_eq!(kept.len(), 2);
    }

    #[test]
    fn truncate_is_noop_at_or_under_cap() {
        let (kept, truncated) = truncate_batches(vec![batch(2), batch(3)], 5);
        assert!(!truncated);
        assert_eq!(kept.iter().map(|b| b.num_rows()).sum::<usize>(), 5);
    }
}

#[cfg(test)]
mod gate_http_tests {
    use super::{add_retry_after, gate_error_response};
    use crate::admission::GateError;
    use axum::http::{header::RETRY_AFTER, StatusCode};
    use axum::response::IntoResponse;
    use std::time::Duration;

    #[test]
    fn busy_maps_to_429_and_timeout_to_504() {
        let (status, body) = gate_error_response(GateError::Busy, "SELECT 1");
        assert_eq!(status, StatusCode::TOO_MANY_REQUESTS);
        assert!(body.0.error.contains("busy"));
        let (status, body) =
            gate_error_response(GateError::Timeout(Duration::from_secs(110)), "SELECT 1");
        assert_eq!(status, StatusCode::GATEWAY_TIMEOUT);
        assert!(body.0.error.contains("110s"));
    }

    #[tokio::test]
    async fn retry_after_added_only_to_429() {
        let busy = add_retry_after((StatusCode::TOO_MANY_REQUESTS, "busy").into_response()).await;
        assert_eq!(busy.headers().get(RETRY_AFTER).unwrap(), "1");
        let ok = add_retry_after((StatusCode::OK, "ok").into_response()).await;
        assert!(ok.headers().get(RETRY_AFTER).is_none());
    }
}

#[cfg(test)]
mod rate_limit_http_tests {
    use super::{enforce_rate_limit, HttpError};
    use crate::flight::introspection::Principal;
    use crate::query_limits::{
        sign_admission, Limits, QueryRateLimiter, RateConfig, ADMISSION_HEADER,
    };
    use axum::http::{header::RETRY_AFTER, HeaderMap, HeaderValue, StatusCode};
    use axum::response::IntoResponse;
    use std::collections::HashMap;

    fn principal(sub: &str) -> Principal {
        Principal {
            sub: sub.into(),
            principal_type: "user".into(),
            email: String::new(),
            is_super_admin: false,
            group_ids: vec![],
            group_names: vec![],
            token_type: "jwt".into(),
            permissions: Default::default(),
        }
    }

    fn limiter(secret: Option<&str>) -> QueryRateLimiter {
        QueryRateLimiter::new(
            RateConfig {
                default: Limits {
                    per_minute: 1,
                    per_hour: 10,
                },
                overrides: HashMap::new(),
            },
            secret.map(String::from),
        )
    }

    #[tokio::test]
    async fn second_query_is_429_with_retry_after_and_envelope() {
        let l = limiter(None);
        let p = principal("u-1");
        let h = HeaderMap::new();
        assert!(enforce_rate_limit(&l, &h, Some(&p)).await.is_ok());
        let err = enforce_rate_limit(&l, &h, Some(&p)).await.unwrap_err();
        assert!(matches!(err, HttpError::RateLimited(_)));
        let resp = err.into_response();
        assert_eq!(resp.status(), StatusCode::TOO_MANY_REQUESTS);
        let retry: u64 = resp
            .headers()
            .get(RETRY_AFTER)
            .unwrap()
            .to_str()
            .unwrap()
            .parse()
            .unwrap();
        assert!((1..=61).contains(&retry));
        let body = axum::body::to_bytes(resp.into_body(), 4096).await.unwrap();
        let json: serde_json::Value = serde_json::from_slice(&body).unwrap();
        assert_eq!(json["error_code"], "RATE_LIMITED");
        assert!(json["detail"].as_str().unwrap().contains("rate limit"));
    }

    #[tokio::test]
    async fn no_principal_is_not_limited() {
        let l = limiter(None);
        for _ in 0..5 {
            assert!(enforce_rate_limit(&l, &HeaderMap::new(), None)
                .await
                .is_ok());
        }
    }

    #[tokio::test]
    async fn admission_header_bypasses_only_with_secret_and_matching_principal() {
        let now = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_secs();
        let token = sign_admission(b"s3cret", "u-1", now);
        let mut h = HeaderMap::new();
        h.insert(ADMISSION_HEADER, HeaderValue::from_str(&token).unwrap());
        let p = principal("u-1");

        let with_secret = limiter(Some("s3cret"));
        assert!(
            enforce_rate_limit(&with_secret, &HeaderMap::new(), Some(&p))
                .await
                .is_ok()
        );
        assert!(
            enforce_rate_limit(&with_secret, &HeaderMap::new(), Some(&p))
                .await
                .is_err()
        );
        assert!(enforce_rate_limit(&with_secret, &h, Some(&p)).await.is_ok());
        // A token minted for another principal does not help.
        assert!(
            enforce_rate_limit(&with_secret, &h, Some(&principal("u-2")))
                .await
                .is_ok()
        ); // own first slot
        assert!(
            enforce_rate_limit(&with_secret, &h, Some(&principal("u-2")))
                .await
                .is_err()
        );

        // Without a configured secret the header is ignored.
        let no_secret = limiter(None);
        assert!(enforce_rate_limit(&no_secret, &h, Some(&p)).await.is_ok());
        assert!(enforce_rate_limit(&no_secret, &h, Some(&p)).await.is_err());
    }
}

#[cfg(test)]
mod lake_gate_http_tests {
    use super::{enforce_lake_gate, HttpError};
    use crate::lake_gate::testing::RecordingGate;
    use crate::lake_gate::AllowAllGate;
    use axum::http::StatusCode;
    use axum::response::IntoResponse;

    #[tokio::test]
    async fn gate_sees_every_referenced_table() {
        let gate = RecordingGate::default();
        enforce_lake_gate(&gate, None, "SELECT * FROM c.n.a JOIN c.n.b USING (id)")
            .await
            .unwrap();
        let calls = gate.calls.lock().unwrap();
        assert_eq!(calls.len(), 1);
        let mut tables = calls[0].1.clone();
        tables.sort();
        assert_eq!(tables, vec!["c.n.a", "c.n.b"]);
    }

    #[tokio::test]
    async fn gate_denial_is_403_policy_denied() {
        let gate = RecordingGate {
            denied: vec!["c.n.secret".into()],
            ..Default::default()
        };
        let err = enforce_lake_gate(&gate, None, "SELECT * FROM c.n.secret")
            .await
            .unwrap_err();
        assert!(matches!(err, HttpError::Denied(_)));
        let resp = err.into_response();
        assert_eq!(resp.status(), StatusCode::FORBIDDEN);
        let body = axum::body::to_bytes(resp.into_body(), 4096).await.unwrap();
        let json: serde_json::Value = serde_json::from_slice(&body).unwrap();
        assert_eq!(json["error_code"], "POLICY_DENIED");
    }

    #[tokio::test]
    async fn policy_error_is_400_policy_error() {
        let resp = HttpError::PolicyError("Hash masking is disabled".into()).into_response();
        assert_eq!(resp.status(), StatusCode::BAD_REQUEST);
        let body = axum::body::to_bytes(resp.into_body(), 4096).await.unwrap();
        let json: serde_json::Value = serde_json::from_slice(&body).unwrap();
        assert_eq!(json["error_code"], "POLICY_ERROR");
        assert_eq!(json["detail"], "Hash masking is disabled");
    }

    #[tokio::test]
    async fn default_gate_allows() {
        assert!(
            enforce_lake_gate(&AllowAllGate, None, "SELECT * FROM c.n.t")
                .await
                .is_ok()
        );
    }
}
